"""Build the watchlist of ticker symbols for each subscriber address."""

from collections import defaultdict

from .database import read_rows

QUERY = """
SELECT COALESCE(json_agg(watchlist), '[]'::json)
FROM (
    SELECT DISTINCT btrim(email) AS email, upper(btrim(ticker)) AS ticker
    FROM public.user_stocks
    WHERE btrim(email) <> '' AND btrim(ticker) <> ''
) AS watchlist;
"""


def load_watchlists():
    watchlists = defaultdict(set)
    for row in read_rows("user_stocks", QUERY):
        watchlists[row["email"]].add(row["ticker"])
    return dict(watchlists)
