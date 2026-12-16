"""Daily immutable Hive snapshots, scheduled at 22:00 UTC (fixed 17:00 EST)."""
import argparse
from datetime import datetime, timedelta, timezone
import fcntl
import json
import logging
import math
import os
from pathlib import Path
import subprocess
import time
import uuid

import exchange_calendars as xcals
import pandas as pd
import psycopg
from psycopg.rows import dict_row
import pyarrow as pa
import pyarrow.parquet as pq
import yfinance as yf

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger('hive-daily')
PRICE_SCHEMA = pa.schema([
    ('ticker', pa.string()), ('close', pa.float64()), ('currency', pa.string()),
    ('market_close_epoch', pa.int64()), ('collected_at_epoch', pa.int64()), ('source', pa.string())])
RESULT_SCHEMA = pa.schema([
    ('jobid', pa.string()), ('ticker', pa.string()), ('time_epoch', pa.int64()),
    ('summary', pa.string()), ('sentiment', pa.string()), ('imported_at_epoch', pa.int64())])
CALENDARS = {'NMS': 'XNYS', 'NGM': 'XNYS', 'NCM': 'XNYS', 'NYQ': 'XNYS',
             'ASE': 'XNYS', 'PCX': 'XNYS', 'BTS': 'XNYS', 'TOR': 'XTSE'}
# Translate only known share classes. Exchange suffixes such as .TO must survive.
YAHOO_SYMBOLS = {'BRK.B': 'BRK-B', 'BRK.A': 'BRK-A'}


def snapshot_epoch(now):
    """Latest scheduled cutoff; fixed UTC so DST never changes the run time."""
    cutoff = now.astimezone(timezone.utc).replace(hour=22, minute=0, second=0, microsecond=0)
    if cutoff > now:
        cutoff -= timedelta(days=1)
    return int(cutoff.timestamp())


def connection(name):
    config = json.loads((ROOT / 'config' / name).read_text())
    config['sslrootcert'] = str(ROOT / 'config' / 'rds-ca-bundle.pem')
    config['sslmode'] = 'verify-full'
    config['connect_timeout'] = 15
    config['options'] = '-c statement_timeout=120000 -c default_transaction_read_only=on'
    return psycopg.connect(**config, row_factory=dict_row)


def load_tickers():
    with connection('user_stocks.connection.json') as conn:
        return [r['ticker'] for r in conn.execute(
            "SELECT DISTINCT upper(btrim(ticker)) ticker FROM public.user_stocks "
            "WHERE btrim(ticker) <> '' ORDER BY ticker")]


def completed_price(history, metadata, ticker, cutoff, collected):
    exchange = metadata.get('exchangeName')
    if exchange not in CALENDARS:
        raise ValueError(f'{ticker}: unsupported exchange {exchange}; configure a calendar')
    calendar = xcals.get_calendar(CALENDARS[exchange])
    eligible = calendar.schedule.loc[:pd.Timestamp(cutoff, unit='s', tz='UTC').date().isoformat()]
    eligible = eligible[eligible['close'] <= pd.Timestamp(cutoff, unit='s', tz='UTC')]
    if eligible.empty:
        raise ValueError(f'{ticker}: no completed session at cutoff')
    session = eligible.index[-1]
    market_close = int(eligible.iloc[-1]['close'].timestamp())
    matches = history.loc[[d.date() == session.date() for d in history.index]]
    if matches.empty:
        raise ValueError(f'{ticker}: missing close for expected session {session.date()}')
    value = float(matches.iloc[-1]['Close'])
    currency = metadata.get('currency')
    if not math.isfinite(value) or value <= 0 or not currency:
        raise ValueError(f'{ticker}: invalid close/currency')
    return dict(ticker=ticker, close=value, currency=currency, market_close_epoch=market_close,
                collected_at_epoch=collected, source='Yahoo Finance / yfinance; auto_adjust=False')


def fetch_price(ticker, cutoff):
    for attempt in range(3):
        try:
            stock = yf.Ticker(YAHOO_SYMBOLS.get(ticker, ticker))
            end = datetime.fromtimestamp(cutoff, timezone.utc) + timedelta(days=1)
            history = stock.history(start=(end-timedelta(days=35)).date().isoformat(),
                                    end=end.date().isoformat(), interval='1d', auto_adjust=False,
                                    actions=False, timeout=30)
            return completed_price(history, stock.get_history_metadata(), ticker, cutoff, int(time.time()))
        except Exception:
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


def hive(sql):
    # SQL is schema text or generated only from validated integers/UUIDs, never source rows.
    result = subprocess.run(['docker', 'exec', '-t', '-e', 'JAVA_TOOL_OPTIONS=--enable-preview --enable-native-access=ALL-UNNAMED -Dorg.jline.terminal.dumb=true', 'equity-hive', '/opt/hive/bin/beeline',
        '-u', 'jdbc:hive2://localhost:10000/default', '-n', 'hive', '--silent=true',
        '--showHeader=false', '--outputformat=tsv2', '-e', sql],
        text=True, capture_output=True, timeout=240)
    if result.returncode:
        raise RuntimeError('Hive query failed: ' + result.stderr[-3000:])
    return result.stdout


def export_results(path, collected):
    count = 0
    with connection('results_reader.connection.json') as conn:
        with conn.cursor(name='hive_export') as cur, pq.ParquetWriter(path, RESULT_SCHEMA) as writer:
            cur.execute('SELECT jobid::text, ticker, floor(extract(epoch FROM time))::bigint AS time_epoch, '
                        'summary, sentiment FROM public.results ORDER BY jobid')
            while rows := cur.fetchmany(1000):
                for row in rows:
                    row['imported_at_epoch'] = collected
                writer.write_table(pa.Table.from_pylist(rows, schema=RESULT_SCHEMA))
                count += len(rows)
    return count


def run(cutoff):
    state_dir = ROOT / 'state'
    state_dir.mkdir(exist_ok=True)
    manifest = state_dir / f'{cutoff}.json'
    if manifest.exists():
        LOG.info('Snapshot already completed epoch=%s', cutoff)
        return json.loads(manifest.read_text())
    tickers = load_tickers()
    LOG.info('Loading %d distinct watchlist tickers for cutoff=%d', len(tickers), cutoff)
    prices = [fetch_price(t, cutoff) for t in tickers]
    # Complete all source reads before publishing either Hive partition.
    version = uuid.uuid4().hex
    paths = {}
    for table in ('closing_prices', 'results'):
        paths[table] = ROOT / 'data' / table / f'snapshot_epoch={cutoff}' / version
        paths[table].mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(prices, schema=PRICE_SCHEMA), paths['closing_prices'] / 'data.parquet')
    result_count = export_results(paths['results'] / 'data.parquet', int(time.time()))
    # Shared files are not secrets; Hive's container UID needs read access.
    for p in paths.values():
        p.chmod(0o755)
        p.parent.chmod(0o755)
        (p / 'data.parquet').chmod(0o644)
    sql = (ROOT / 'schema.sql').read_text()
    for table in paths:
        location = f'file:///data/{table}/snapshot_epoch={cutoff}/{version}'
        sql += f"\nALTER TABLE equity.{table} ADD IF NOT EXISTS PARTITION(snapshot_epoch={cutoff}) LOCATION '{location}';"
        sql += f"\nALTER TABLE equity.{table} PARTITION(snapshot_epoch={cutoff}) SET LOCATION '{location}';"
    # These views advance only after both new partitions were registered.
    for table in paths:
        sql += f'\nCREATE OR REPLACE VIEW equity.latest_{table} AS SELECT * FROM equity.{table} WHERE snapshot_epoch={cutoff};'
    hive(sql)
    report = {'snapshot_epoch':cutoff, 'completed_at_epoch':int(time.time()),
              'tickers':tickers, 'price_rows':len(prices), 'result_rows':result_count, 'version':version}
    tmp = manifest.with_suffix('.tmp')
    tmp.write_text(json.dumps(report, indent=2)+'\n')
    os.replace(tmp, manifest)
    LOG.info('Completed %s', json.dumps(report))
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    (ROOT / 'state').mkdir(exist_ok=True)
    with (ROOT / 'state' / 'load.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cutoff = snapshot_epoch(datetime.now(timezone.utc))
        if args.dry_run:
            print(json.dumps({'snapshot_epoch':cutoff, 'tickers':load_tickers()}))
        else:
            print(json.dumps(run(cutoff)))

if __name__ == '__main__':
    main()
