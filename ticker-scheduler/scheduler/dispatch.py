"""Read distinct stock tickers from RDS and publish Kafka crawl jobs."""
import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
import subprocess
from uuid import uuid4

from aiokafka import AIOKafkaProducer
from aiokafka.errors import KafkaError

LOG = logging.getLogger('ticker-scheduler')
CONFIG = Path(__file__).resolve().parents[2] / 'rds-databases' / 'user_stocks.connection.json'
SQL = """SELECT COALESCE(json_agg(ticker ORDER BY ticker), '[]'::json)
FROM (SELECT DISTINCT upper(btrim(ticker)) AS ticker
      FROM public.user_stocks WHERE btrim(ticker) <> '') AS tickers;"""

def load_tickers(config_path):
    config = json.loads(Path(config_path).read_text())
    mapping = {'host': 'PGHOST', 'port': 'PGPORT', 'dbname': 'PGDATABASE',
               'user': 'PGUSER', 'password': 'PGPASSWORD',
               'sslmode': 'PGSSLMODE', 'sslrootcert': 'PGSSLROOTCERT'}
    env = dict(os.environ, PGCONNECT_TIMEOUT='10', PGOPTIONS='-c statement_timeout=30000')
    env.update({mapping[key]: str(value) for key, value in config.items() if key in mapping})
    result = subprocess.run(['/usr/bin/psql', '-X', '-At', '-v', 'ON_ERROR_STOP=1', '-c', SQL],
                            env=env, capture_output=True, text=True, timeout=45)
    if result.returncode:
        raise RuntimeError('Database query failed: ' + result.stderr.strip())
    return json.loads(result.stdout)

async def run(tickers, bootstrap_servers, topic):
    if not tickers:
        return 0

    producer = AIOKafkaProducer(bootstrap_servers=bootstrap_servers, acks='all',
                                request_timeout_ms=10_000)
    failed = 0
    try:
        await producer.start()
        for ticker in tickers:
            job_id = str(uuid4())
            value = json.dumps({'job_id': job_id, 'ticker': ticker, 'hours': 24}).encode()
            try:
                await producer.send_and_wait(topic, key=ticker.encode(), value=value)
            except (KafkaError, TimeoutError):
                failed += 1
                LOG.exception('Kafka publish failed ticker=%s job_id=%s', ticker, job_id)
            else:
                LOG.info('Queued ticker=%s job_id=%s', ticker, job_id)
    finally:
        await producer.stop()
    LOG.info('Finished total=%d queued=%d failed=%d', len(tickers), len(tickers) - failed, failed)
    return 1 if failed else 0

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=CONFIG)
    parser.add_argument('--bootstrap-servers', default=os.getenv('KAFKA_BOOTSTRAP_SERVERS', '127.0.0.1:9092'))
    parser.add_argument('--topic', default=os.getenv('KAFKA_CRAWL_TOPIC', 'ticker-crawl-jobs'))
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    try:
        tickers = load_tickers(args.config)
        LOG.info('Loaded %d distinct tickers', len(tickers))
        if args.dry_run:
            print(json.dumps(tickers))
            return 0
        return asyncio.run(run(tickers, args.bootstrap_servers, args.topic))
    except Exception:
        LOG.exception('Dispatch failed')
        return 1

if __name__ == '__main__':
    raise SystemExit(main())
