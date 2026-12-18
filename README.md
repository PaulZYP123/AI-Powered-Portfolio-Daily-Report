# AI-Powered Portfolio Daily Report

## Architecture

1. The [web app](frontend/) verifies the subscriber’s email and lets them manage their watchlist. The watchlist API stores one PostgreSQL row per `(userid, ticker)` in Amazon RDS.
2. The scheduler reads all watchlists and dispatches each distinct ticker once. The crawler collects Google News RSS headlines and uses Redis to deduplicate them.
3. In V2, the encoder converts headlines to vectors so the crawler can group related stories. The language model uses those stories and recent history from Hive to generate a summary and sentiment rating. The crawler saves the result in RDS.
4. The digest worker groups subscriptions by email, sends reports through Amazon SES and tracks delivery in SQLite. The warehouse loader writes historical data to Hive for future analysis.

### Repository layout

| Directory | Contents |
| --- | --- |
| `frontend/` | Subscription page and browser requests |
| `backend/services/` | `emailVerification`, `stock-CRUD`, `ticker-scheduler`, `crawler`, `encoder`, `emailing` and `warehouse-loader` |
| `backend/databases/` | PostgreSQL schemas, Redis configuration, Hive tables and SQLite state |
| `backend/test/` | Cross-service checks and manual test instructions |
| `docs/` | [V1 architecture](docs/V1/Architecture.md) and [V2 pipeline diagrams](docs/V2/Architecture.md) |
