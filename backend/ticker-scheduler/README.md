# Daily ticker scheduler

At 9:00 a.m. Toronto time every day, cron starts `ticker-scheduler.service`.
Missed runs while the machine is off are skipped. Systemd prevents overlapping
executions of the scheduler.

The scheduler reads `public.user_stocks` from RDS using the existing TLS reader.
It trims whitespace, uppercases tickers, drops blanks and duplicates, and
publishes one record per ticker to Kafka. The ticker is the Kafka key. The JSON
value contains `job_id` (a UUID), `ticker`, and `hours` (24). An empty ticker list
exits successfully without contacting Kafka. The scheduler waits for each publish
acknowledgment and exits unsuccessfully if any publish fails.

`news-crawler-worker.service` consumes those jobs and calls the existing crawler,
which stores news in Redis and analyzes headlines. The worker uses the job ID as
the results table's primary key so redelivery cannot add a second result row for
the same job. Kafka redelivery can still repeat fetching and analysis. The lookback
window ends when the worker begins a crawl. A manual scheduler rerun generates new
jobs for all the tickers currently in RDS.

## Configuration

Set the broker and topic names in the environment. The common environment
variables are `KAFKA_BOOTSTRAP_SERVERS` (defaults to `127.0.0.1:9092`) and
`KAFKA_CRAWL_TOPIC` (defaults to `ticker-crawl-jobs`). The worker also reads
`KAFKA_CRAWL_GROUP` (defaults to `news-crawler`) and `KAFKA_CRAWL_DEAD_LETTER_TOPIC`
(defaults to `<work-topic>.dead-letter`). Create the configured topics before use.

Tests run with `.venv/bin/python -m unittest discover -s tests -v`.
