"""Persist only the five analysis result columns using the restricted RDS writer."""
import asyncio
from datetime import datetime
import json
import os
from pathlib import Path
from uuid import UUID, uuid4

import psycopg


class ResultStorageError(RuntimeError):
    pass


async def save_result(ticker: str, completed_at: datetime, opinion: dict, *, job_id: UUID | None = None) -> None:
    try:
        config = json.loads(Path(os.environ.get(
            'RESULTS_DB_CONFIG', Path(__file__).resolve().parents[2] / 'rds-databases' / 'results.connection.json'
        )).read_text())
        # Explicitly parameterized; no article payloads, reasoning or provider metadata.
        async with asyncio.timeout(15):
            connection = await psycopg.AsyncConnection.connect(
                **config, connect_timeout=5, options='-c statement_timeout=5000')
            async with connection:
                query = ('INSERT INTO public.results (jobid, ticker, time, summary, sentiment) '
                         'VALUES (%s, %s, %s, %s, %s)')
                # jobid is the table's only unique key. Omitting the conflict target
                # lets the restricted writer handle a replay without SELECT privileges.
                if job_id is not None:
                    query += ' ON CONFLICT DO NOTHING'
                await connection.execute(
                    query, (job_id or uuid4(), ticker, completed_at, opinion['summary'], opinion['sentiment']),
                )
    except (OSError, ValueError, KeyError, psycopg.Error, TimeoutError) as exc:
        # Credentials and SQL parameters must never appear in the public error.
        raise ResultStorageError('Could not save analysis to results database') from exc
