"""On-demand Google News RSS crawler backed by Redis (Python 3.11+)."""

from __future__ import annotations

import argparse
import asyncio
import calendar
import json
import logging
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any, TypedDict
from uuid import UUID

import feedparser
import httpx
import redis.asyncio as redis
from redis.exceptions import RedisError

from llm_analysis.headline_analysis import AnalysisError, HeadlineAnalyzer, analyzer_from_env
from results_store.storage import ResultStorageError, save_result

from redis_store.storage import STORE_NEWS, redis_client

LOGGER = logging.getLogger(__name__)
RSS_URL = "https://news.google.com/rss/search"
TTL_SECONDS = 7 * 24 * 60 * 60
MAX_HOURS = TTL_SECONDS // 3600



class NewsItem(TypedDict):
    title: str
    link: str
    published: str
    summary: str


class AnalysisResult(TypedDict):
    ticker: str
    date: str
    hours: int
    status: str
    item_count: int
    items: list[NewsItem]
    analysis: dict[str, Any] | None


class CrawlResult(TypedDict):
    ticker: str
    date: str
    hours: int
    fetched: int
    stored: int
    duplicates: int
    skipped: int
    analysis: AnalysisResult


class CrawlError(RuntimeError):
    """Fetch, parsing, or storage failed; the crawl did not complete."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def validate_hours(hours: int) -> int:
    if type(hours) is not int or not 1 <= hours <= MAX_HOURS:
        raise ValueError(f"hours must be an integer between 1 and {MAX_HOURS}")
    return hours


def normalize_ticker(ticker: str) -> str:
    ticker = ticker.strip().upper()
    if not re.fullmatch(r"[A-Z0-9^][A-Z0-9.^=-]{0,31}", ticker):
        raise ValueError("Ticker must be 1–32 letters/digits or . ^ = - (e.g. AAPL).")
    return ticker


def news_keys(ticker: str, day: date) -> tuple[str, str]:
    suffix = f"{normalize_ticker(ticker)}:{day.isoformat()}"
    return f"news:seen:{suffix}", f"news:data:{suffix}"




class NewsCrawler:
    """Reusable async service; callers own the supplied Redis/HTTP clients."""

    def __init__(
        self,
        db: redis.Redis,
        http: httpx.AsyncClient,
        *,
        clock: Callable[[], datetime] = utc_now,
        attempts: int = 3,
        retry_delay: float = 1.0,
        analyzer: HeadlineAnalyzer | None = None,
    ) -> None:
        if attempts < 1:
            raise ValueError("attempts must be positive")
        self.db = db
        self.http = http
        self.clock = clock
        self.attempts = attempts
        self.retry_delay = retry_delay
        self.analyzer = analyzer

    async def _fetch(self, ticker: str) -> bytes:
        for attempt in range(self.attempts):
            try:
                response = await self.http.get(
                    RSS_URL,
                    params={"q": ticker, "hl": "en-US", "gl": "US", "ceid": "US:en"},
                    timeout=20.0,
                )
                response.raise_for_status()
                return response.content
            except httpx.HTTPError as exc:
                retryable = not isinstance(exc, httpx.HTTPStatusError) or (
                    exc.response.status_code == 429 or exc.response.status_code >= 500
                )
                LOGGER.warning("RSS fetch failed for %s (attempt %d): %s", ticker, attempt + 1, exc)
                if not retryable or attempt + 1 == self.attempts:
                    raise CrawlError(f"RSS fetch failed for {ticker}") from exc
                await asyncio.sleep(self.retry_delay * 2**attempt)
        raise AssertionError("unreachable")

    async def crawl(self, ticker: str, *, hours: int = 24, job_id: UUID | None = None) -> CrawlResult:
        ticker = normalize_ticker(ticker)
        hours = validate_hours(hours)
        # Freeze the window once so crawling and analysis share exact boundaries.
        now = self.clock().astimezone(timezone.utc)
        cutoff = now - timedelta(hours=hours)
        day = now.date()
        seen_key, data_key = news_keys(ticker, day)
        content = await self._fetch(ticker)
        try:
            feed = await asyncio.to_thread(feedparser.parse, content)
        except Exception as exc:
            LOGGER.exception("Unable to parse RSS for %s", ticker)
            raise CrawlError(f"RSS parse failed for {ticker}") from exc
        if not feed.get("version") or (feed.get("bozo") and not feed.entries):
            raise CrawlError(f"Invalid RSS for {ticker}: {feed.get('bozo_exception', 'unknown format')}")
        if feed.get("bozo"):
            LOGGER.warning("Recoverable RSS parsing issue for %s: %s", ticker, feed.get("bozo_exception"))

        stored = duplicates = skipped = 0
        for entry in feed.entries:
            try:
                parsed = entry.get("published_parsed")
                if not parsed:
                    raise ValueError("missing or invalid publication date")
                # feedparser date tuples are already UTC; never use local mktime.
                published = datetime.fromtimestamp(calendar.timegm(parsed), timezone.utc)
                if not cutoff <= published <= now:
                    skipped += 1
                    continue
                title = str(entry.get("title", "")).strip()
                link = str(entry.get("link", "")).strip()
                if not title or not link:
                    raise ValueError("missing title or link")
                item: NewsItem = {
                    "title": title,
                    "link": link,
                    "published": published.isoformat(),
                    "summary": str(entry.get("summary", "")),
                }
            except (TypeError, ValueError, OverflowError) as exc:
                skipped += 1
                LOGGER.warning("Skipping malformed entry for %s: %s", ticker, exc)
                continue
            try:
                added = await self.db.eval(
                    STORE_NEWS, 2, seen_key, data_key,
                    title, json.dumps(item, ensure_ascii=False), TTL_SECONDS,
                )
            except RedisError as exc:
                LOGGER.exception("Redis write failed for %s; completed writes can be retried safely", ticker)
                raise CrawlError(f"Redis storage failed for {ticker}") from exc
            stored += int(added)
            duplicates += int(not added)

        LOGGER.info("Crawl %s [%s]: fetched=%d stored=%d duplicates=%d skipped=%d",
                    ticker, day, len(feed.entries), stored, duplicates, skipped)
        analysis = await self.llm_analysis(ticker, hours=hours, as_of=now, job_id=job_id)
        return {
            "ticker": ticker, "date": day.isoformat(), "hours": hours, "fetched": len(feed.entries),
            "stored": stored, "duplicates": duplicates, "skipped": skipped,
            "analysis": analysis,
        }

    async def llm_analysis(self, ticker: str, *, hours: int = 24,
                           as_of: datetime | None = None, job_id: UUID | None = None) -> AnalysisResult:
        """Analyze stored news published within the requested rolling window."""
        ticker = normalize_ticker(ticker)
        hours = validate_hours(hours)
        now = (as_of if as_of is not None else self.clock()).astimezone(timezone.utc)
        cutoff = now - timedelta(hours=hours)
        day = now.date()
        try:
            # Existing keys are bucketed by crawl date. Include prior buckets so
            # midnight and feeds dropping older entries do not hide stored news.
            rows = []
            bucket_day = cutoff.date()
            while bucket_day <= day:
                _, data_key = news_keys(ticker, bucket_day)
                rows.extend(await self.db.lrange(data_key, 0, -1))
                bucket_day += timedelta(days=1)
        except RedisError as exc:
            LOGGER.exception("Redis read failed during analysis for %s", ticker)
            raise CrawlError(f"Redis analysis read failed for {ticker}") from exc
        items: list[NewsItem] = []
        seen_titles: set[str] = set()
        for row in rows:
            try:
                item = json.loads(row)
                if not isinstance(item, dict) or not all(
                    isinstance(item.get(field), str)
                    for field in ("title", "link", "published", "summary")
                ):
                    raise ValueError("invalid news payload")
                if not item["title"].strip():
                    raise ValueError("empty title")
                published = datetime.fromisoformat(item["published"])
                if published.tzinfo is None:
                    raise ValueError("publication timestamp must include a timezone")
                if not cutoff <= published <= now or item["title"] in seen_titles:
                    continue
                seen_titles.add(item["title"])
                items.append(NewsItem(**{field: item[field] for field in NewsItem.__annotations__}))
            except (ValueError, TypeError) as exc:
                LOGGER.warning("Skipping invalid stored payload for %s: %s", ticker, exc)
        LOGGER.info("LLM analysis %s [%s]: retrieved %d valid items (%d rows); sample titles=%s",
                    ticker, day, len(items), len(rows), [item["title"] for item in items[:5]])
        result: AnalysisResult = {
            "ticker": ticker, "date": day.isoformat(), "hours": hours, "status": "no_news",
            "item_count": len(items), "items": items, "analysis": None,
        }
        if not items:
            return result
        try:
            analyzer = self.analyzer if self.analyzer is not None else analyzer_from_env()
            result["analysis"] = await analyzer.analyze(ticker, [item["title"] for item in items])
            try:
                await save_result(ticker, utc_now(), result["analysis"], job_id=job_id)
            except ResultStorageError as exc:
                LOGGER.error("Results database write failed for %s", ticker)
                raise CrawlError("Results database is unavailable; analysis was not saved") from exc
            result["status"] = "completed"
        except AnalysisError as exc:
            # Do not turn successfully crawled news into a failed HTTP request.
            LOGGER.warning("LLM analysis failed for %s [%s]: %s", ticker, day, exc)
            result["status"] = "analysis_failed"
        return result


async def llm_analysis(ticker: str, *, hours: int = 24) -> AnalysisResult:
    """Analyze stored news from the last hours hours for a ticker."""
    async with redis_client() as db, httpx.AsyncClient() as http:
        return await NewsCrawler(db, http).llm_analysis(ticker, hours=hours)


async def crawl(ticker: str, *, hours: int = 24) -> CrawlResult:
    """Fetch news and analyze headlines within a rolling publication window."""
    async with redis_client() as db, httpx.AsyncClient(
        follow_redirects=True, headers={"User-Agent": "EquityNewsCrawler/1.0"}
    ) as http:
        return await NewsCrawler(db, http).crawl(ticker, hours=hours)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticker", help="Stock ticker, e.g. AAPL or BRK.B")
    parser.add_argument("--hours", type=int, default=24, help="Lookback hours (1–168; default: 24)")
    parser.add_argument("--analysis-only", action="store_true", help="Read Redis news in the requested window without fetching RSS")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        result = (await llm_analysis(args.ticker, hours=args.hours) if args.analysis_only
                  else await crawl(args.ticker, hours=args.hours))
    except (ValueError, CrawlError) as exc:
        LOGGER.error("Request failed: %s", exc)
        raise SystemExit(1) from exc
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
