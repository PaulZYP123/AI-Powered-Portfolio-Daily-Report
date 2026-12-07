"""HTTP interface for the financial news crawler."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from redis.exceptions import RedisError

from crawler.request import CrawlRequest
from crawler.service import CrawlError, CrawlResult, NewsCrawler, redis_client
from llm_analysis.headline_analysis import request_deadline
from results_store.storage import ResultStorageError

LOGGER = logging.getLogger(__name__)
REQUEST_TIMEOUT_SECONDS = 90


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    async with redis_client() as db, httpx.AsyncClient(
        follow_redirects=True,
        headers={"User-Agent": "EquityNewsCrawler/1.0"},
        limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
    ) as http:
        await db.ping()
        app.state.crawler = NewsCrawler(db, http)
        app.state.crawl_slots = asyncio.Semaphore(4)
        yield


app = FastAPI(title="Equity News Crawler", version="1.0.0", lifespan=lifespan)


def get_crawler(request: Request) -> NewsCrawler:
    return request.app.state.crawler


@app.get("/health")
async def health(crawler: Annotated[NewsCrawler, Depends(get_crawler)]) -> dict[str, str]:
    """Readiness probe, including Redis connectivity."""
    try:
        await crawler.db.ping()
    except RedisError as exc:
        LOGGER.warning("Redis health check failed: %s", exc)
        raise HTTPException(503, "Redis is unavailable") from exc
    return {"status": "ok"}


@app.post("/crawl", response_model=None, responses={
    502: {"description": "RSS fetch or parsing failed"},
    503: {"description": "Redis is unavailable"},
    504: {"description": "Crawl exceeded its time limit"},
})
async def crawl_news(
    payload: CrawlRequest,
    request: Request,
    response: Response,
    crawler: Annotated[NewsCrawler, Depends(get_crawler)],
) -> CrawlResult:
    """Crawl news in a rolling window and return counts, articles, and sentiment."""
    response.headers["Cache-Control"] = "no-store"
    token = request_deadline.set(time.monotonic() + REQUEST_TIMEOUT_SECONDS)
    try:
        # Includes time spent queued; bounds work on the small EC2 instance.
        async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
            async with request.app.state.crawl_slots:
                return await crawler.crawl(payload.ticker, hours=payload.hours)
    except TimeoutError as exc:
        LOGGER.warning("Crawl timed out for %s", payload.ticker)
        raise HTTPException(504, "Crawl timed out; retrying is safe") from exc
    except CrawlError as exc:
        LOGGER.exception("Crawl request failed for %s", payload.ticker)
        if isinstance(exc.__cause__, ResultStorageError):
            raise HTTPException(503, "Results database is unavailable; analysis was not saved") from exc
        if isinstance(exc.__cause__, RedisError):
            raise HTTPException(503, "Redis is unavailable; retrying is safe") from exc
        raise HTTPException(502, "News feed could not be fetched or parsed; retry later") from exc
    finally:
        request_deadline.reset(token)
