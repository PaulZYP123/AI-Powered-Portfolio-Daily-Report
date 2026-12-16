import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from aiokafka import TopicPartition
from aiokafka.errors import KafkaConnectionError

from crawler.service import CrawlError
from crawler.worker import consume


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.job_id = uuid4()
        self.message = SimpleNamespace(
            topic='jobs', partition=0, offset=3, key=b'AAPL',
            value=json.dumps({'ticker': ' aapl ', 'hours': 24, 'job_id': str(self.job_id)}).encode(),
        )
        self.consumer = MagicMock(commit=AsyncMock())
        self.consumer.__aiter__.return_value = [self.message]
        self.producer = AsyncMock()
        self.crawler = MagicMock(crawl=AsyncMock(return_value={'analysis': {'status': 'completed'}}))

    async def consume_one(self):
        await consume(self.consumer, self.producer, 'failed-jobs', self.crawler)

    async def test_success_commits_after_crawling(self):
        self.consumer.commit.side_effect = lambda _: self.crawler.crawl.assert_awaited_once_with(
            'AAPL', hours=24, job_id=self.job_id,
        )
        await self.consume_one()
        self.consumer.commit.assert_awaited_once_with({TopicPartition('jobs', 0): 4})
        self.producer.send_and_wait.assert_not_awaited()

    @patch('crawler.worker.asyncio.sleep', new_callable=AsyncMock)
    async def test_transient_failure_retries_with_same_job_id(self, sleep):
        self.crawler.crawl.side_effect = [CrawlError('unavailable'), {'analysis': {'status': 'no_news'}}]
        with self.assertLogs('crawler.worker', level='WARNING'):
            await self.consume_one()
        self.assertEqual(self.crawler.crawl.await_count, 2)
        self.assertEqual(self.crawler.crawl.await_args_list[0], self.crawler.crawl.await_args_list[1])
        self.producer.send_and_wait.assert_not_awaited()
        self.consumer.commit.assert_awaited_once()
        sleep.assert_awaited_once_with(1)

    @patch('crawler.worker.asyncio.sleep', new_callable=AsyncMock)
    async def test_analysis_failure_routes_job_before_commit(self, _sleep):
        self.crawler.crawl.return_value = {'analysis': {'status': 'analysis_failed'}}
        self.consumer.commit.side_effect = lambda _: self.producer.send_and_wait.assert_awaited_once_with(
            'failed-jobs', key=b'AAPL', value=self.message.value,
            headers=[('source', b'jobs:0:3'), ('failure', b'analysis_failed')],
        )
        with self.assertLogs('crawler.worker', level='WARNING'):
            await self.consume_one()
        self.assertEqual(self.crawler.crawl.await_count, 3)
        self.consumer.commit.assert_awaited_once()

    async def test_invalid_kafka_message_goes_to_dead_letter(self):
        self.message.value = b'not-json'
        with self.assertLogs('crawler.worker', level='ERROR'):
            await self.consume_one()
        self.producer.send_and_wait.assert_awaited_once_with(
            'failed-jobs', key=b'AAPL', value=b'not-json',
            headers=[('source', b'jobs:0:3'), ('failure', b'invalid_job')],
        )
        self.crawler.crawl.assert_not_awaited()
        self.consumer.commit.assert_awaited_once()

    async def test_dead_letter_publish_failure_leaves_offset_uncommitted(self):
        self.message.value = b'not-json'
        self.producer.send_and_wait.side_effect = KafkaConnectionError('unavailable')
        with self.assertRaises(KafkaConnectionError):
            await self.consume_one()
        self.consumer.commit.assert_not_awaited()
