import json
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import psycopg
from results_store.storage import ResultStorageError, save_result

class ResultsStoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_five_fields_are_parameterized(self):
        connection = AsyncMock()
        connection.__aenter__.return_value = connection
        now = datetime.now(timezone.utc)
        opinion = dict(summary="Company's demand improves", sentiment='bullish', reasoning='private', basis='headlines_only')
        with patch('results_store.storage.Path.read_text', return_value=json.dumps({'host':'example'})), \
             patch('results_store.storage.psycopg.AsyncConnection.connect', new_callable=AsyncMock, return_value=connection):
            await save_result('AAPL', now, opinion)
        query, values = connection.execute.call_args.args
        self.assertIn('(jobid, ticker, time, summary, sentiment)', query)
        self.assertIsInstance(values[0], UUID)
        self.assertEqual(values[1:], ('AAPL', now, opinion['summary'], 'bullish'))
        self.assertNotIn(opinion['summary'], query)
        connection.__aexit__.assert_awaited_once()

    async def test_database_error_is_safe(self):
        with patch('results_store.storage.Path.read_text', return_value='{}'), \
             patch('results_store.storage.psycopg.AsyncConnection.connect', side_effect=psycopg.OperationalError('secret')):
            with self.assertRaisesRegex(ResultStorageError, '^Could not save analysis to results database$'):
                await save_result('AAPL', datetime.now(timezone.utc), {'summary':'x','sentiment':'mixed'})

    async def test_queued_replay_uses_existing_job_id(self):
        connection = AsyncMock()
        job_id = uuid4()
        with patch('results_store.storage.Path.read_text', return_value='{}'), \
             patch('results_store.storage.psycopg.AsyncConnection.connect', new_callable=AsyncMock, return_value=connection):
            await save_result('AAPL', datetime.now(timezone.utc), {'summary': 'x', 'sentiment': 'mixed'}, job_id=job_id)
        query, values = connection.execute.call_args.args
        self.assertTrue(query.endswith('ON CONFLICT DO NOTHING'))
        self.assertEqual(values[0], job_id)
