"""Integration tests against an isolated Redis DB, with mocked RSS HTTP responses."""

from __future__ import annotations

import asyncio
import json
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from xml.sax.saxutils import escape

import httpx
import redis.asyncio as redis

from crawler.service import CrawlError, NewsCrawler, TTL_SECONDS, news_keys, normalize_ticker
from llm_analysis.headline_analysis import AnalysisError

NOW = datetime(2026, 11, 3, 12, tzinfo=timezone.utc)


def entry(title: str, published: str = "Tue, 03 Nov 2026 08:00:00 GMT") -> str:
    return (f"<item><title>{escape(title)}</title><link>https://example.com/news</link>"
            f"<pubDate>{escape(published)}</pubDate><description>A summary</description></item>")


def feed(*entries: str) -> str:
    return ('<?xml version="1.0"?><rss version="2.0"><channel>'
            '<title>News</title><link>https://example.com</link><description>News</description>'
            + "".join(entries) + "</channel></rss>")


@unittest.skipUnless(os.environ.get("TEST_REDIS_URL"), "Set TEST_REDIS_URL to a test Redis DB")
class CrawlerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = redis.from_url(os.environ["TEST_REDIS_URL"], decode_responses=True)
        await self.db.ping()
        self.ticker = "TEST" + uuid.uuid4().hex[:16].upper()
        self.keys = news_keys(self.ticker, NOW.date())
        self.clients: list[httpx.AsyncClient] = []
        self.analyzer = AsyncMock()
        writer_patch = patch('crawler.service.save_result', new_callable=AsyncMock)
        self.writer = writer_patch.start()
        self.addCleanup(writer_patch.stop)
        self.analyzer.analyze.return_value = {
            "summary": "Headline summary", "sentiment": "mixed",
            "reasoning": "Conflicting headline evidence", "basis": "headlines_only",
        }

    async def asyncTearDown(self) -> None:
        # Delete only this test's randomly named buckets; never flush a DB.
        for offset in range(8):
            await self.db.delete(*news_keys(self.ticker, NOW.date() - timedelta(days=offset)))
        await self.db.aclose()
        for client in self.clients:
            await client.aclose()

    def crawler(self, content: str = "", handler=None, clock=lambda: NOW) -> NewsCrawler:
        def respond(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.host, "news.google.com")
            self.assertEqual(request.url.path, "/rss/search")
            self.assertEqual(dict(request.url.params), {
                "q": self.ticker, "hl": "en-US", "gl": "US", "ceid": "US:en",
            })
            return httpx.Response(200, text=content)
        http = httpx.AsyncClient(transport=httpx.MockTransport(handler or respond))
        self.clients.append(http)
        return NewsCrawler(self.db, http, clock=clock, retry_delay=0, analyzer=self.analyzer)

    async def test_filter_utc_dedup_payload_ttl_and_auto_analysis(self) -> None:
        service = self.crawler(feed(
            entry("Today"), entry("Today"),
            entry("Yesterday", "Mon, 02 Nov 2026 08:00:00 GMT"),
            entry("Tomorrow", "Wed, 04 Nov 2026 08:00:00 GMT"),
            entry("UTC today", "Mon, 02 Nov 2026 23:30:00 -0500"),
            entry("Bad date", "invalid"),
            '<item><title>No date</title></item>',
        ))
        with patch.object(service, "llm_analysis", wraps=service.llm_analysis) as analysis:
            result = await service.crawl(self.ticker.lower())
        analysis.assert_awaited_once_with(self.ticker, hours=24, as_of=NOW, job_id=None)
        self.assertEqual((result["stored"], result["duplicates"], result["skipped"]), (2, 1, 4))
        self.assertEqual(result["analysis"]["item_count"], 2)
        self.assertEqual(result["analysis"]["status"], "completed")
        self.assertEqual(result["analysis"]["analysis"]["sentiment"], "mixed")
        self.analyzer.analyze.assert_awaited_once_with(self.ticker, ["Today", "UTC today"])
        self.assertEqual(await self.db.scard(self.keys[0]), 2)
        rows = await self.db.lrange(self.keys[1], 0, -1)
        self.assertEqual(json.loads(rows[0]), {
            "title": "Today", "link": "https://example.com/news",
            "published": "2026-11-03T08:00:00+00:00", "summary": "A summary",
        })
        for key in self.keys:
            self.assertTrue(TTL_SECONDS - 10 <= await self.db.ttl(key) <= TTL_SECONDS)
        again = await service.crawl(self.ticker)
        self.assertEqual(again["stored"], 0)
        self.assertEqual(again["analysis"]["item_count"], 2)

    async def test_concurrent_crawls_store_each_title_once(self) -> None:
        service = self.crawler(feed(entry("Same title")))
        results = await asyncio.gather(*(service.crawl(self.ticker) for _ in range(12)))
        self.assertEqual(sum(result["stored"] for result in results), 1)
        self.assertEqual(await self.db.llen(self.keys[1]), 1)

    async def test_rolling_window_boundaries_and_timezone(self) -> None:
        result = await self.crawler(feed(
            entry("Exactly 24h", "Mon, 02 Nov 2026 12:00:00 GMT"),
            entry("Just inside", "Mon, 02 Nov 2026 12:00:01 GMT"),
            entry("Just outside", "Mon, 02 Nov 2026 11:59:59 GMT"),
            entry("Now", "Tue, 03 Nov 2026 12:00:00 GMT"),
            entry("Future", "Tue, 03 Nov 2026 12:00:01 GMT"),
            entry("Offset boundary", "Mon, 02 Nov 2026 07:00:00 -0500"),
        )).crawl(self.ticker)
        self.assertEqual((result["stored"], result["skipped"]), (4, 2))
        self.assertEqual(result["hours"], 24)
        self.assertEqual(result["analysis"]["hours"], 24)
        self.assertEqual(result["analysis"]["item_count"], 4)

    async def test_custom_window_filters_previously_cached_items(self) -> None:
        service = self.crawler(feed(
            entry("Recent", "Tue, 03 Nov 2026 11:00:00 GMT"),
            entry("Older", "Mon, 02 Nov 2026 08:00:00 GMT"),
        ))
        wide = await service.crawl(self.ticker, hours=48)
        self.assertEqual(wide["analysis"]["item_count"], 2)
        narrow = await service.crawl(self.ticker, hours=2)
        self.assertEqual([item["title"] for item in narrow["analysis"]["items"]], ["Recent"])
        stored = await service.llm_analysis(self.ticker, hours=2)
        self.assertEqual(stored["item_count"], 1)

    async def test_prior_bucket_survives_midnight_and_is_deduplicated(self) -> None:
        earlier = NOW - timedelta(hours=14)
        await self.crawler(feed(entry("Prior day", "Mon, 02 Nov 2026 20:00:00 GMT")),
                           clock=lambda: earlier).crawl(self.ticker)
        empty = await self.crawler(feed()).crawl(self.ticker)
        self.assertEqual(empty["analysis"]["item_count"], 1)
        repeated = await self.crawler(feed(
            entry("Prior day", "Mon, 02 Nov 2026 20:00:00 GMT"),
        )).crawl(self.ticker)
        self.assertEqual(repeated["analysis"]["item_count"], 1)
        expired = await self.crawler(feed(), clock=lambda: NOW + timedelta(hours=9)).llm_analysis(self.ticker)
        self.assertEqual(expired["status"], "no_news")

    async def test_invalid_hours_fail_before_network(self) -> None:
        service = self.crawler(feed())
        with patch.object(service, "_fetch", new_callable=AsyncMock) as fetch:
            for hours in (0, 169, -1, True, 1.5, "24"):
                with self.subTest(hours=hours), self.assertRaises(ValueError):
                    await service.crawl(self.ticker, hours=hours)
            fetch.assert_not_awaited()

    async def test_empty_feed_still_analyzes(self) -> None:
        result = await self.crawler(feed()).crawl(self.ticker)
        self.assertEqual(result["analysis"]["items"], [])
        self.assertEqual(result["analysis"]["status"], "no_news")
        self.analyzer.analyze.assert_not_awaited()
        self.assertEqual(await self.db.exists(*self.keys), 0)

    async def test_invalid_feed_fails_without_analysis(self) -> None:
        service = self.crawler("<html><body>Error page</body></html>")
        with patch.object(service, "llm_analysis", new_callable=AsyncMock) as analysis:
            with self.assertRaises(CrawlError):
                await service.crawl(self.ticker)
            analysis.assert_not_awaited()

    async def test_parser_exception(self) -> None:
        with patch("crawler.service.feedparser.parse", side_effect=ValueError("parser failure")):
            with self.assertRaises(CrawlError):
                await self.crawler(feed()).crawl(self.ticker)

    async def test_network_failure_is_retried_and_not_analyzed(self) -> None:
        requests = 0
        def handler(request):
            nonlocal requests
            requests += 1
            raise httpx.ConnectError("offline", request=request)
        service = self.crawler(handler=handler)
        with patch.object(service, "llm_analysis", new_callable=AsyncMock) as analysis:
            with self.assertRaises(CrawlError):
                await service.crawl(self.ticker)
            analysis.assert_not_awaited()
        self.assertEqual(requests, 3)

    async def test_transient_http_failure_recovers(self) -> None:
        requests = 0
        def handler(request):
            nonlocal requests
            requests += 1
            return httpx.Response(503 if requests == 1 else 200, text=feed(entry("Recovered")))
        result = await self.crawler(handler=handler).crawl(self.ticker)
        self.assertEqual(requests, 2)
        self.assertEqual(result["stored"], 1)

    async def test_permanent_http_error_is_not_retried(self) -> None:
        requests = 0
        def handler(request):
            nonlocal requests
            requests += 1
            return httpx.Response(403)
        with self.assertRaises(CrawlError):
            await self.crawler(handler=handler).crawl(self.ticker)
        self.assertEqual(requests, 1)

    async def test_wrong_type_does_not_create_seen_marker(self) -> None:
        await self.db.set(self.keys[1], "wrong type")
        with self.assertRaises(CrawlError):
            await self.crawler(feed(entry("Must not be marked seen"))).crawl(self.ticker)
        self.assertFalse(await self.db.exists(self.keys[0]))

    async def test_corrupt_stored_json_is_skipped(self) -> None:
        service = self.crawler(feed(entry("Valid")))
        await service.crawl(self.ticker)
        await self.db.rpush(self.keys[1], "broken JSON", "{}", "null")
        result = await service.llm_analysis(self.ticker)
        self.assertEqual(result["item_count"], 1)

    async def test_analysis_failure_preserves_crawl_and_redis_news(self) -> None:
        self.analyzer.analyze.side_effect = AnalysisError("model timed out")
        result = await self.crawler(feed(entry("Still stored"))).crawl(self.ticker)
        self.assertEqual(result["stored"], 1)
        self.assertEqual(result["analysis"]["status"], "analysis_failed")
        self.assertIsNone(result["analysis"]["analysis"])
        self.assertEqual(result["analysis"]["items"][0]["title"], "Still stored")
        self.assertEqual(await self.db.llen(self.keys[1]), 1)
        self.writer.assert_not_awaited()

    async def test_completed_analysis_is_saved(self) -> None:
        result = await self.crawler(feed(entry('Headline'))).crawl(self.ticker)
        self.assertEqual(result['analysis']['status'], 'completed')
        self.writer.assert_awaited_once()
        ticker, completed_at, opinion = self.writer.call_args.args
        self.assertEqual(ticker, self.ticker)
        self.assertIsNotNone(completed_at.tzinfo)
        self.assertEqual(opinion, self.analyzer.analyze.return_value)

    async def test_results_failure_does_not_report_completed(self) -> None:
        from results_store.storage import ResultStorageError
        self.writer.side_effect = ResultStorageError('offline')
        with self.assertRaisesRegex(CrawlError, 'analysis was not saved'):
            await self.crawler(feed(entry('Headline'))).crawl(self.ticker)
        self.assertEqual(await self.db.llen(self.keys[1]), 1)

    async def test_missing_configuration_is_reported_without_losing_items(self) -> None:
        service = self.crawler(feed(entry("Existing")))
        await service.crawl(self.ticker)
        service.analyzer = None
        with patch("crawler.service.analyzer_from_env", side_effect=AnalysisError("not configured")):
            result = await service.llm_analysis(self.ticker)
        self.assertEqual(result["status"], "analysis_failed")
        self.assertEqual(result["item_count"], 1)

    async def test_analysis_uses_crawl_date_when_run_crosses_midnight(self) -> None:
        clock = iter([NOW, NOW + timedelta(days=1)])
        result = await self.crawler(feed(entry("Today")), clock=lambda: next(clock)).crawl(self.ticker)
        self.assertEqual(result["analysis"]["date"], NOW.date().isoformat())
        self.assertEqual(result["analysis"]["item_count"], 1)

    async def test_tickers_are_isolated(self) -> None:
        service = self.crawler(feed(entry("Only ours")))
        await service.crawl(self.ticker)
        other = await service.llm_analysis("OTHER" + uuid.uuid4().hex[:10])
        self.assertEqual(other["items"], [])


class TickerTests(unittest.TestCase):
    def test_normalization(self) -> None:
        self.assertEqual(normalize_ticker(" aapl "), "AAPL")
        self.assertEqual(normalize_ticker("brk.b"), "BRK.B")

    def test_invalid_tickers(self) -> None:
        for ticker in ("", " ", "AAPL:2026-11-03", "AAPL MSFT", "A" * 33):
            with self.subTest(ticker=ticker), self.assertRaises(ValueError):
                normalize_ticker(ticker)


if __name__ == "__main__":
    unittest.main()
