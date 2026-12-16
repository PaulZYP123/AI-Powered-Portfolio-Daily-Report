"""Run the real CRUD -> scheduler -> crawler -> Redis/LLM -> RDS workflow."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
from uuid import uuid4

import httpx
import psycopg
import redis

ROOT = Path(__file__).resolve().parents[2]

def check(condition, message):
    if not condition:
        raise RuntimeError(message)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ticker', default='AAPL', help='Use a ticker with recent news; default AAPL')
    args = parser.parse_args()
    ticker = args.ticker.strip().upper()
    check(re.fullmatch(r'[A-Z0-9^][A-Z0-9.^=-]{0,31}', ticker), 'Invalid ticker')
    for service in ['stock-crud', 'news-crawler-api', 'crond']:
        subprocess.run(['systemctl', 'is-active', '--quiet', service], check=True)
    status = subprocess.check_output(['systemctl', 'show', 'ticker-scheduler', '-p', 'ActiveState', '--value'], text=True).strip()
    check(status not in ['activating', 'active', 'deactivating'], 'Scheduler is already running; retry after it finishes')
    schedule = Path('/etc/cron.d/ticker-scheduler').read_text()
    check('CRON_TZ=America/Toronto' in schedule and '0 9 * * *' in schedule,
          'Expected daily 9:00 a.m. Toronto cron schedule is missing')
    credentials = ROOT / 'rds-databases'
    token = (credentials / 'stock-crud.env').read_text().strip().split('=', 1)[1]
    config = json.loads((credentials / 'results.connection.json').read_text())
    admin = json.loads((credentials / 'state.json').read_text())['results']
    config.update(user='db_admin', password=admin['admin_password'])
    users = ['workflow-' + uuid4().hex for _ in range(2)]
    with httpx.Client(base_url='http://127.0.0.1:8001', headers={'Authorization':'Bearer '+token}, timeout=20) as client:
        try:
            client.get('/health').raise_for_status()
            httpx.get('http://127.0.0.1:8000/health', timeout=10).raise_for_status()
            for user in users:
                response = client.post('/stocks', json=dict(userid=user, username='Workflow verification',
                                        email='verify@example.com', ticker=ticker))
                check(response.status_code == 201, 'CRUD create failed: ' + response.text)
                check(client.get(f'/stocks/{user}/{ticker}').status_code == 200, 'CRUD read failed')
            print('PASS: two temporary user subscriptions created through CRUD API', flush=True)
            output = subprocess.check_output(['python3', '-m', 'scheduler.dispatch', '--dry-run'],
                                               cwd=ROOT / 'ticker-scheduler', text=True)
            tickers = json.loads(output)
            check(tickers.count(ticker) == 1, 'Ticker was not deduplicated')
            print(f'PASS: scheduler deduplicated {ticker}; {len(tickers)} total tickers will be crawled', flush=True)
            started = datetime.now(timezone.utc)
            # Starts the exact systemd job used by cron, rather than a test replacement.
            subprocess.run(['sudo', 'systemctl', 'start', 'ticker-scheduler.service'], check=True)
            result = subprocess.check_output(['systemctl', 'show', 'ticker-scheduler', '-p', 'Result', '--value'], text=True).strip()
            check(result == 'success', 'Scheduler failed; inspect its journal')
            print('PASS: installed scheduler completed', flush=True)
            with redis.Redis.from_url('redis://127.0.0.1:6379/0') as cache:
                keys = list(cache.scan_iter(match=f'news:data:{ticker}:*'))
                check(any(cache.llen(key) > 0 for key in keys), 'No Redis news found; ticker may have no recent news')
            print('PASS: crawler news exists in Redis', flush=True)
            with psycopg.connect(**config, connect_timeout=10) as connection:
                rows = connection.execute('SELECT jobid, ticker, time, summary, sentiment FROM public.results '
                                          'WHERE ticker = %s AND time >= %s ORDER BY time DESC',
                                          (ticker, started)).fetchall()
            check(rows, 'No new RDS result: check crawler logs for no_news or analysis_failed')
            jobid, symbol, completed, summary, sentiment = rows[0]
            check(summary and sentiment in ['bullish', 'bearish', 'neutral', 'mixed'], 'Invalid analysis result')
            print('PASS: new LLM analysis saved to RDS', flush=True)
            print(json.dumps(dict(jobid=str(jobid), ticker=symbol, time=completed.isoformat(),
                                  summary=summary, sentiment=sentiment), indent=2))
        finally:
            for user in users:
                response = client.delete(f'/stocks/{user}/{ticker}')
                check(response.status_code in [204, 404], 'Temporary subscription cleanup failed: ' + response.text)
            print('Temporary subscriptions removed; real news and analysis results retained.', flush=True)

if __name__ == '__main__':
    main()
