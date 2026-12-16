# Stock CRUD service

Dedicated Python 3.11 service for `user_stocks.public.user_stocks` on RDS.
Folders: `api/` (HTTP endpoints and validation), `database/` (parameterized SQL),
`tests/` (unit and live checks).

Runs as `stock-crud.service` at `http://127.0.0.1:8001`. Interactive API docs:
`http://127.0.0.1:8001/docs` on this EC2. Remote clients can use an SSH tunnel:
`ssh -L 8001:127.0.0.1:8001 YOUR_HOST` and browse localhost:8001.
Port 8001 is not opened to the internet.

All `/stocks` endpoints require `Authorization: Bearer TOKEN`. The generated token
is in `../rds-databases/stock-crud.env` (mode 600). In interactive docs,
click Authorize and enter that token. This is a shared management credential granting
access to all users' subscriptions; it is not individual-user authentication.
`userid` is a database identifier, not verified identity.

| Method | Path | Operation |
|---|---|---|
| POST | `/stocks` | Create with userid, username, email, ticker |
| GET | `/stocks?userid=USER&limit=100&offset=0` | List; userid filter optional |
| GET | `/stocks/{userid}/{ticker}` | Read one subscription |
| PUT | `/stocks/{userid}/{ticker}` | Replace username, email, ticker; userid stays fixed |
| DELETE | `/stocks/{userid}/{ticker}` | Delete one subscription |
| DELETE | `/stocks/by-email` | Delete every subscription with the supplied email address |
| GET | `/health` | Database readiness, no authentication required |

Create example JSON:
```json
{"userid":"u123","username":"Alice","email":"alice@example.com","ticker":"AAPL"}
```

PUT uses the same fields except userid. Tickers are trimmed and uppercased.
Duplicate (userid, ticker) pairs return 409; missing rows return 404; invalid input
returns 422; missing/invalid credentials return 401; database failures return 503.
Listing is paginated (maximum 1000 rows per request). Responses are not cacheable.
Each row retains its own username/email; edits affect only that subscription.

To delete by email, send a JSON body such as `{"email":"alice@example.com"}` to
`DELETE /stocks/by-email`. It applies across all user IDs and matches the stored
address exactly after trimming whitespace from the input. It returns HTTP 200
with `{"deleted_count":3}`, or `{"deleted_count":0}` when no rows match.

The email unsubscribe page uses the same delete-by-email operation and matches the
trimmed address used to group digests. A signed link opens a confirmation page.
Submitting the form removes the subscriptions and displays **Unsubscribe successful**.
See [emailing setup](../emailing/README.md#enable-unsubscribe-links) for HTTPS and signing configuration.

The service has its own `.venv` and dedicated `stock_crud` database account,
with SELECT/INSERT/UPDATE/DELETE only on `public.user_stocks`. Connection settings
are in `../rds-databases/stock_crud.connection.json` (mode 600).
TLS verifies the RDS certificate and hostname. Existing scheduler reader and crawler
results writer permissions are unchanged. Stock changes are picked up on the next
scheduled ticker run; CRUD requests do not trigger crawls immediately.

Logs: `sudo journalctl -u stock-crud.service`.
Restart: `sudo systemctl restart stock-crud.service`.
Unit tests: `PYTHONPATH=.. .venv/bin/python -m unittest discover -s tests -v` from this folder.
Live CRUD check: `.venv/bin/python -m tests.live_smoke` from this folder; creates
unique verification records and removes them afterward.

Full real workflow (including paid LLM calls):
`../news-crawler/.venv/bin/python ../stock-CRUD/tests/workflow.py --ticker AAPL`.
This creates two temporary subscriptions, verifies scheduler deduplication, manually
starts the same job used by cron, checks Redis and a newly saved RDS analysis, then
deletes the temporary subscriptions. It runs all subscribed tickers, not just the
test ticker. Real news and results are retained. Use a ticker with recent news.
This verifies the installed cron configuration and manually runs its command;
confirming automatic firing requires checking the journal after the next 9:00 a.m. Toronto time run.
