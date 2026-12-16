# Financial ticker news crawler

Service layout: `api/` (HTTP endpoints), `crawler/` (RSS fetching and orchestration),
`redis_store/` (Redis connection and atomic storage), `llm_analysis/` (analysis and
provider adapters), `results_store/` (RDS writer), and `tests/`. Redis runs as a separate database daemon;
Redis and LLM integration code are modules within this crawler service.
The other application service lives in `backend/ticker-scheduler`.

Successful LLM analyses are saved directly to RDS `results.public.results` using
the restricted writer account. Each row contains only `jobid` (UUID), `ticker`,
`time` (UTC completion timestamp), `summary`, and `sentiment`. Reasoning, article
payloads, and provider metadata are not saved in PostgreSQL. Empty feeds and failed
analyses produce no result row. A database failure raises a crawl error (HTTP 503)
instead of reporting completion. Each manual CLI or HTTP crawl creates a new job ID.
The Kafka worker reuses the ID from the queued job across retries and redelivery.

Connection settings default to the protected
`backend/rds-databases/results.connection.json` file; override its path with
`RESULTS_DB_CONFIG`. Connections use the file's TLS verification settings.

## Run with Python 3.11+

```bash
cd backend/news-crawler
.venv/bin/python -m crawler.service AAPL
.venv/bin/python -m crawler.service AAPL --analysis-only
.venv/bin/python -m crawler.service SPCX --hours 48
```

Or use the installed on-demand systemd service:

```bash
sudo systemctl start news-crawler@AAPL.service
sudo journalctl -u news-crawler@AAPL.service -n 50 --no-pager
```

This is a `Type=oneshot` service: successful completion leaves it inactive with
exit status 0. There is no polling schedule. Supply the
desired ticker each time. Redis starts automatically at boot.

## HTTP API

The daily scheduler uses `news-crawler-worker.service`, which reads jobs from
Kafka and calls `NewsCrawler` directly. Queue setup and inspection are documented
in the [ticker scheduler README](../ticker-scheduler/README.md).

The examples use a local FastAPI server on port 8000.

```bash
curl --fail-with-body --max-time 100 http://localhost:8000/crawl \
  -H 'Content-Type: application/json' \
  -d '{"ticker":"AAPL","hours":24}'

curl --fail http://localhost:8000/health
```

`POST /crawl` waits for the crawl and automatic headline analysis, then returns the
same JSON as the CLI: ticker, UTC request date, hours, fetched/stored/duplicate/skipped counts,
and `analysis` containing stored news within the requested window and the model's opinion. Input is
normalized to uppercase. Errors: 422 invalid input, 502 feed failure, 503 Redis
unavailable or server busy, 504 crawl timeout. Requests have a 90-second limit
including queue time; at most four crawls run concurrently. Completed Redis
writes are retained if a request times out; retries remain deduplicated.

`hours` is optional and defaults to 24. Supply an integer from 1 to 168 (seven
days, matching Redis retention); invalid values return HTTP 422. For example,
`{"ticker":"SPCX","hours":48}` requests the last 48 hours. Both endpoints of
the publication window are inclusive; future-dated entries are excluded.
The window ends at request processing time and is shared by crawling and analysis.
The RSS source may return fewer articles than exist; increasing the window does
not guarantee complete historical coverage.

Interactive API documentation is at `http://localhost:8000/docs`.
This development endpoint uses plain HTTP and network-level IP restrictions,
without API authentication. Add TLS and authentication before allowing wider
access. If your public IP changes, update the port-8000 security-group rule.

On EC2:

```bash
sudo systemctl status news-crawler-api
sudo journalctl -u news-crawler-api -n 50 --no-pager
```

To run locally, use `.venv/bin/uvicorn api.app:app --host 127.0.0.1 --port 8000`.

## Async Python API

```python
import asyncio
from crawler.service import crawl, llm_analysis

async def main():
    result = await crawl("AAPL", hours=24)  # Analyze headlines in the last 24 hours.
    print(result["stored"], result["analysis"]["item_count"])
    existing = await llm_analysis("AAPL", hours=48)  # Stored news without fetching RSS.
    print(existing)

asyncio.run(main())
```

For concurrent requests, `NewsCrawler(db, http)` lets callers reuse their
`redis.asyncio.Redis` and `httpx.AsyncClient` connections. Callers own those
clients and must close them. Top-level helpers manage their own clients.

## Behavior

- Normalizes ticker case and URL-encodes it as the RSS `q` parameter. Uses
  `hl=en-US&gl=US&ceid=US:en`.
- Fetches with HTTPX asynchronously; parses response bytes using
  `await asyncio.to_thread(feedparser.parse, content)`.
- Retains entries published between the frozen UTC request time minus `hours`
  and that request time (default: last 24 hours). Invalid dates or
  missing titles/links are logged and skipped; missing summaries become `""`.
- Saves `title`, `link`, ISO-8601 UTC `published`, and `summary` as JSON.
  RSS summary HTML is retained as data; escape/sanitize it before rendering.
- Uses `SADD news:seen:{ticker}:{YYYY-MM-DD}` for title deduplication and
  `RPUSH news:data:{ticker}:{YYYY-MM-DD}` for payloads. The exact trimmed title
  is the deduplication key. Deduplication is per ticker and per date.
- Runs SADD, conditional RPUSH, and EXPIRE atomically in a Redis Lua script.
  Both keys receive a rolling 604800-second (7-day) TTL, refreshed whenever a
  valid in-window entry is processed, including duplicates. Empty feeds do
  not create empty keys. This implementation targets standalone Redis.
- Automatically invokes `NewsCrawler.llm_analysis()` after a successful crawl,
  even when no new articles were added. It reads stored items from crawl-date
  buckets intersecting the window, filters by publication timestamp, and
  deduplicates titles across buckets. It logs count and sample titles and returns `{ticker, date, hours,
  status, item_count, items, analysis}`. The configured LLM analyzes the numbered
  headline list; it does not read full articles or use the RSS HTML summary.
- A crawl freezes its UTC window at start and passes it to analysis, so midnight
  cannot split a run. Standalone `llm_analysis(ticker, hours=24)` freezes a fresh
  window. The response `date` is the UTC date of the window end, not a restriction
  to articles published on that date. Redis keys remain bucketed by crawl date.
- Retries network errors, HTTP 429, and 5xx up to 3 attempts with backoff and
  a 20-second HTTP timeout. Other HTTP errors fail immediately. Invalid feeds
  fail; recoverable parser warnings with usable entries are logged.
- Redis failures raise `CrawlError`; already completed writes remain safe to
  retry. Analysis is not invoked on a failed crawl. The CLI exits nonzero.

## LLM analysis

Configure the model through environment variables. Set `OPENAI_MODEL` to override the default model.

```ini
LLM_PROVIDER=openai
GEMINI_MODEL=gemini-3.5-flash-lite
LLM_TIMEOUT_SECONDS=45
LLM_MAX_INPUT_BYTES=16000
LLM_MAX_OUTPUT_TOKENS=1024
```

Provide `OPENAI_API_KEY` through a private runtime environment. For Gemini, set `LLM_PROVIDER=gemini` and provide `GEMINI_API_KEY`. Keep credentials outside the repository.

Every valid stored news item contributes its title. The model receives a
numbered list with untrusted data separated from system instructions. It is
asked to use only the supplied evidence, explain conflicting signals, and avoid
invented article details or price predictions. Output must pass strict JSON
validation. `analysis.analysis` contains:

```json
{
  "summary": "A concise summary of the headline themes.",
  "sentiment": "mixed",
  "reasoning": "An explanation supported by the supplied headlines.",
  "basis": "headlines_only"
}
```

Sentiment is one of `bullish`, `bearish`, `neutral`, or `mixed`. This describes
headline sentiment, not future returns. The RSS item `summary` remains feed HTML;
the new generated summary is under `analysis.analysis.summary` in `/crawl`.

The outer analysis object preserves `ticker`, `date`, `item_count`, and `items`:

- `status: completed`: validated summary and sentiment are present.
- `status: no_news`: no valid headlines; model is not called; `analysis: null`.
- `status: analysis_failed`: unavailable credentials/model access, provider error,
  timeout, or invalid output; news is retained and `analysis` is null. A completed
  crawl still returns HTTP 200, so clients must inspect this status.

All titles are processed. Prompts exceeding the configured UTF-8 byte budget
are split into batches, then their summaries are recursively combined. The
budget includes instructions and numbering; configure it below the selected
model's context limit, leaving room for output and protocol overhead. It is a
conservative input budget, not a model-specific tokenizer. No headlines are
silently truncated. An individual oversized title or non-compressing reduction
fails explicitly. Batches share a single async client and a total 45-second
analysis timeout, further shortened by the remaining HTTP 90-second budget.
Cancellation closes the client. Output tokens are explicitly capped at 1024.
Each call (including a repeat crawl or analysis-only run) can incur provider charges.

## Configuration and installation

`REDIS_URL` defaults to `redis://127.0.0.1:6379/0`. Redis is local to EC2 and
bound to loopback; no Redis security-group ingress is required.

```bash
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

`requirements.lock` records the exact versions tested on EC2; use
`pip install -r requirements.lock` to reproduce that environment. The installed
`redis6` package provides `redis6-server`, `redis6-cli`, and `redis6.service`.
It uses its packaged persistence settings; this is not a managed Redis service
or a backup strategy. The root disk is deleted when the EC2 instance is terminated.

## Tests

```bash
TEST_REDIS_URL=redis://127.0.0.1:6379/15 .venv/bin/python -m unittest discover -s tests -v
```

Tests mock HTTP and use real Redis to verify concurrency, deduplication, TTLs,
UTC dates, automatic analysis, retries, malformed feeds/payloads, and storage
failures. They create random ticker keys and delete only those keys afterward.
Without `TEST_REDIS_URL`, Redis integration tests are skipped.
HTTP contract tests in `test_api.py` run without Redis and verify input validation,
JSON responses, error mapping, health checks, and request timeouts.
`test_headline_analysis.py` mocks all provider calls. The crawler tests inject a
mock analyzer. Running the tests requires no model credentials or inference charges.

Library references: [redis-py asyncio](https://redis.readthedocs.io/en/stable/examples/asyncio_examples.html),
[feedparser UTC date parsing](https://feedparser.readthedocs.io/en/latest/date-parsing/),
[HTTPX async requests](https://www.python-httpx.org/async/),
[FastAPI lifespan](https://fastapi.tiangolo.com/advanced/events/).
