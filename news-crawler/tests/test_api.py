"""HTTP contract tests with mocked crawler/Redis; no network or Redis needed."""

import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from redis.exceptions import ConnectionError as RedisConnectionError

from api.app import app, get_crawler
from crawler.service import CrawlError


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_results_database_failure_returns_503(self) -> None:
        from results_store.storage import ResultStorageError
        error = CrawlError('analysis was not saved')
        error.__cause__ = ResultStorageError('unavailable')
        self.crawler.crawl.side_effect = error
        response = await self.client.post('/crawl', json={'ticker': 'AAPL'})
        self.assertEqual(response.status_code, 503)
        self.assertIn('analysis was not saved', response.json()['detail'])

    async def asyncSetUp(self) -> None:
        self.crawler = Mock()
        self.result = {
            "ticker": "AAPL", "date": "2026-11-03", "fetched": 2,
            "stored": 1, "duplicates": 1, "skipped": 0,
            "analysis": {"ticker": "AAPL", "date": "2026-11-03", "status": "no_news",
                         "item_count": 0, "items": [], "analysis": None},
        }
        self.crawler.crawl = AsyncMock(return_value=self.result)
        self.crawler.db.ping = AsyncMock(return_value=True)
        app.dependency_overrides[get_crawler] = lambda: self.crawler
        app.state.crawl_slots = asyncio.Semaphore(4)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        app.dependency_overrides.clear()

    async def test_crawl_returns_json_and_normalizes_ticker(self) -> None:
        response = await self.client.post("/crawl", json={"ticker": " aapl "})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), self.result)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.crawler.crawl.assert_awaited_once_with("AAPL", hours=24)

    async def test_custom_hours(self) -> None:
        response = await self.client.post("/crawl", json={"ticker": "SPCX", "hours": 48})
        self.assertEqual(response.status_code, 200)
        self.crawler.crawl.assert_awaited_once_with("SPCX", hours=48)

    async def test_invalid_hours_are_rejected(self) -> None:
        for hours in (0, -1, 169, 1.5, True, "24", None):
            with self.subTest(hours=hours):
                response = await self.client.post("/crawl", json={"ticker": "AAPL", "hours": hours})
                self.assertEqual(response.status_code, 422)
        self.crawler.crawl.assert_not_awaited()

    async def test_bad_input_is_rejected_before_crawling(self) -> None:
        for body in ({}, {"ticker": ""}, {"ticker": "AAPL:bad"}, {"ticker": 123}, {"ticker": "A" * 65}):
            with self.subTest(body=body):
                response = await self.client.post("/crawl", json=body)
                self.assertEqual(response.status_code, 422)
        self.crawler.crawl.assert_not_awaited()

    async def test_malformed_json(self) -> None:
        response = await self.client.post("/crawl", content="{", headers={"Content-Type": "application/json"})
        self.assertEqual(response.status_code, 422)

    async def test_health(self) -> None:
        response = await self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    async def test_analysis_failure_still_returns_news_with_200(self) -> None:
        self.result["analysis"]["status"] = "analysis_failed"
        response = await self.client.post("/crawl", json={"ticker": "AAPL"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["analysis"]["status"], "analysis_failed")

    async def test_unhealthy_redis(self) -> None:
        self.crawler.db.ping.side_effect = RedisConnectionError("offline")
        response = await self.client.get("/health")
        self.assertEqual(response.status_code, 503)

    async def test_feed_failure_is_502(self) -> None:
        self.crawler.crawl.side_effect = CrawlError("untrusted upstream detail")
        response = await self.client.post("/crawl", json={"ticker": "AAPL"})
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("untrusted upstream detail", response.text)

    async def test_redis_failure_is_503(self) -> None:
        error = CrawlError("storage failure")
        error.__cause__ = RedisConnectionError("offline")
        self.crawler.crawl.side_effect = error
        response = await self.client.post("/crawl", json={"ticker": "AAPL"})
        self.assertEqual(response.status_code, 503)

    async def test_timeout_is_504_and_releases_slot(self) -> None:
        async def slow_crawl(ticker, *, hours):
            await asyncio.Event().wait()
        self.crawler.crawl.side_effect = slow_crawl
        with patch("api.app.REQUEST_TIMEOUT_SECONDS", 0.01):
            response = await self.client.post("/crawl", json={"ticker": "AAPL"})
        self.assertEqual(response.status_code, 504)
        self.assertEqual(app.state.crawl_slots._value, 4)


if __name__ == "__main__":
    unittest.main()
