CREATE DATABASE IF NOT EXISTS equity;
CREATE EXTERNAL TABLE IF NOT EXISTS equity.closing_prices (
 ticker STRING, close DOUBLE, currency STRING, market_close_epoch BIGINT,
 collected_at_epoch BIGINT, source STRING
) PARTITIONED BY (snapshot_epoch BIGINT)
STORED AS PARQUET LOCATION 'file:///data/closing_prices';
CREATE EXTERNAL TABLE IF NOT EXISTS equity.results (
 jobid STRING, ticker STRING, time_epoch BIGINT, summary STRING, sentiment STRING,
 imported_at_epoch BIGINT
) PARTITIONED BY (snapshot_epoch BIGINT)
STORED AS PARQUET LOCATION 'file:///data/results';
