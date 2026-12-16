import json
import unittest
from unittest.mock import AsyncMock, patch
from uuid import UUID

from aiokafka.errors import KafkaConnectionError

from scheduler import dispatch


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    @patch('scheduler.dispatch.AIOKafkaProducer')
    async def test_publishes_one_keyed_job_per_ticker(self, factory):
        producer = factory.return_value = AsyncMock()
        self.assertEqual(await dispatch.run(['AAPL', 'MSFT'], 'localhost:9092', 'jobs'), 0)
        producer.start.assert_awaited_once()
        producer.stop.assert_awaited_once()
        self.assertEqual(producer.send_and_wait.await_count, 2)
        ids = set()
        for ticker, call in zip(('AAPL', 'MSFT'), producer.send_and_wait.await_args_list):
            self.assertEqual(call.args, ('jobs',))
            self.assertEqual(call.kwargs['key'], ticker.encode())
            payload = json.loads(call.kwargs['value'])
            ids.add(UUID(payload.pop('job_id')))
            self.assertEqual(payload, {'ticker': ticker, 'hours': 24})
        self.assertEqual(len(ids), 2)

    @patch('scheduler.dispatch.AIOKafkaProducer')
    async def test_failed_publish_does_not_skip_remaining_tickers(self, factory):
        producer = factory.return_value = AsyncMock()
        producer.send_and_wait.side_effect = [KafkaConnectionError('unavailable'), None]
        with self.assertLogs('ticker-scheduler', level='INFO'):
            self.assertEqual(await dispatch.run(['AAPL', 'MSFT'], 'localhost:9092', 'jobs'), 1)
        self.assertEqual(producer.send_and_wait.await_count, 2)
        self.assertEqual(producer.send_and_wait.await_args.kwargs['key'], b'MSFT')
        producer.stop.assert_awaited_once()

    @patch('scheduler.dispatch.AIOKafkaProducer')
    async def test_empty_ticker_list_needs_no_broker(self, factory):
        self.assertEqual(await dispatch.run([], 'localhost:9092', 'jobs'), 0)
        factory.assert_not_called()
