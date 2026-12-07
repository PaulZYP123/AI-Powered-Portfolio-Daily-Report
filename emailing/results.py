"""Read the latest analysis per ticker within the past 24 hours."""

from dataclasses import dataclass

from .database import read_rows

QUERY = """
SELECT COALESCE(json_agg(latest), '[]'::json)
FROM (
    SELECT DISTINCT ON (upper(btrim(ticker)))
        upper(btrim(ticker)) AS ticker, jobid, time, sentiment, summary
    FROM public.results
    WHERE time >= statement_timestamp() - interval '24 hours'
      AND time <= statement_timestamp()
      AND btrim(ticker) <> ''
    ORDER BY upper(btrim(ticker)), time DESC, jobid DESC
) AS latest;
"""


@dataclass(frozen=True)
class Result:
    ticker: str
    jobid: str
    time: str
    sentiment: str
    summary: str


def load_results():
    return {row["ticker"]: Result(**row) for row in read_rows("results", QUERY)}
