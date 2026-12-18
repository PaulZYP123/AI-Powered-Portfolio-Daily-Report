# AI-Powered Portfolio Daily Report

See the [V2 architecture](docs/V2/Architecture.md) for data flows and diagrams.

## Services

| Location | Purpose |
| --- | --- |
| `backend/services/emailVerification/` | Verifies email addresses and manages sign-in sessions. |
| `backend/services/stock-CRUD/` | Manages watchlist subscriptions. |
| `backend/services/ticker-scheduler/` | Schedules news collection once per distinct ticker. |
| `backend/services/crawler/` | Collects news, groups related headlines and generates sentiment summaries. |
| `backend/services/encoder/` | Converts headlines into vectors for clustering. |
| `backend/services/emailing/` | Sends daily portfolio digests. |
| `backend/services/warehouse-loader/` | Loads historical data into Hive. |

## Databases

| Location | Purpose |
| --- | --- |
| `backend/databases/rds-databases/` | PostgreSQL on Amazon RDS stores watchlists and analysis results. |
| `backend/databases/redis/` | Redis caches news and tracks duplicate headlines. |
| `backend/databases/apache-hive/` | Apache Hive stores historical sentiment and stock returns. |
| `backend/databases/sqlite/` | SQLite tracks email deliveries and browser sessions. |
