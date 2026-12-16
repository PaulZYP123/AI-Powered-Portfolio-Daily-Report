# PostgreSQL databases

Use the SQL files in this directory for the watchlist and analysis schemas. Configure separate database roles for read and write access. Keep credentials and TLS settings in private, untracked connection files.

Tables: `user_stocks.public.user_stocks` contains `userid`, `username`, `email`, and `ticker` (all required text). The primary key is `(userid, ticker)`, allowing multiple stocks per user. `results.public.results` contains `jobid` (generated UUID primary key), `ticker` (text), `time` (timestamp with time zone, defaults to insertion time), `summary` (text), and `sentiment` (text). All fields are required. PostgreSQL stores the unquoted `JobID` identifier as `jobid`. Both tables were created empty, and application read/insert checks passed; the insert check was rolled back.
