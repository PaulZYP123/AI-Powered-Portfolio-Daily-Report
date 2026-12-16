# Equity Hive warehouse

The loader uses Hive with persistent Parquet storage. Configure the container and database connections locally. Host configuration and deployment scripts stay outside Git.

## Daily load

`hive-daily.timer` runs at **22:00 UTC every day**, equivalent to **17:00 fixed
EST (UTC−5)** throughout the year. It does not shift with daylight saving time.
A missed timer runs after startup; it loads the latest scheduled cutoff only.
The service retries failures after five minutes, up to four starts in two hours.
All stored time fields and the `snapshot_epoch` partition are Unix epoch seconds.

1. Read the distinct, trimmed, uppercase union of tickers in RDS
   `user_stocks.public.user_stocks` using a read-only TLS connection.
2. Fetch the most recent completed session's unadjusted `Close` from Yahoo Finance
   via yfinance. The feed uses `BRK-B` and `BRK-A` for `BRK.B` and `BRK.A`.
   Stored rows retain the watchlist symbol. Exchange suffixes such as `.TO`
   are unchanged. Supported exchanges are US NYSE/Nasdaq/Arca/BATS/AMEX and
   Toronto. Unsupported exchanges or missing expected closes fail the load visibly.
   Weekend/holiday runs use the preceding trading session; early closes use the
   exchange calendar. `market_close_epoch` retains the actual session close time.
3. Copy all rows from RDS `results.public.results` into Hive, converting the source
   `time` column to `time_epoch`. Source RDS databases are never modified.
4. Write versioned Parquet files and register the daily partitions. Successful
   cutoffs have a manifest in `state/`; rerunning them is a no-op. A failed attempt
   can leave unreferenced version directories, but retries repoint partitions
   instead of appending duplicate records. A local lock prevents overlapping loads.

Source reads complete before publishing. Hive DDL across two tables is not one
transaction; check the success manifest if a failure occurs during registration.
Views advance after both partitions have registered. Historical snapshots repeat
source result rows intentionally; use the latest view for the current copy.
The market feed is an unofficial Yahoo interface and can fail or be rate-limited;
errors fail the service rather than silently substituting stale prices.

## Tables and queries

- `equity.closing_prices`: ticker, close, currency, market_close_epoch,
  collected_at_epoch, source; partitioned by snapshot_epoch.
- `equity.results`: jobid, ticker, time_epoch, summary, sentiment,
  imported_at_epoch; partitioned by snapshot_epoch.
- `equity.latest_closing_prices` and `equity.latest_results`: latest published views.

```bash
cd backend/apache-hive
./query.sh -e 'SELECT * FROM equity.latest_closing_prices;'
./query.sh -e 'SELECT jobid, ticker, time_epoch FROM equity.latest_results LIMIT 10;'
systemctl list-timers hive-daily.timer
sudo journalctl -u hive-daily.service -n 80 --no-pager
sudo systemctl start hive-daily.service
.venv/bin/python daily_load.py --dry-run
.venv/bin/python -m unittest discover -s tests -v
```

Hive JDBC (10000) and Web UI (10002) bind only to loopback. To access the UI:
`ssh -L 10002:127.0.0.1:10002 YOUR_HOST`, then open `http://localhost:10002`.
Database access is private and restricted by security group. `config/` contains
read-only database passwords; never commit or share it.

## Operations

`hive-server.service` starts Hive on boot. Its Derby metastore is in `metastore/`;
warehouse files are in `warehouse/`, and imported snapshots are under `data/`.
Back up these together with `state/` while Hive and the loader are stopped.
Do not run a second Hive process against this Derby metastore.
`requirements.lock` records installed Python versions. Hive's current Beeline client
requires Java preview/native access flags and a pseudo-terminal; `query.sh` and the
loader supply them. Container logs rotate at three 10 MB files.
