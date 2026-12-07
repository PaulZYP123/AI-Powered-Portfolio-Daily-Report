"""Match subscriber watchlists to recent results and format plain-text digests."""


def build_digests(watchlists, results):
    for address, watchlist in sorted(watchlists.items()):
        entries = [results[ticker] for ticker in sorted(watchlist & results.keys())]
        if entries:
            yield address, entries


def format_digest(entries):
    return "\n\n".join(
        f"{number}. {entry.ticker}: ({entry.sentiment.strip()}) {entry.summary.strip()}"
        for number, entry in enumerate(entries, start=1)
    )
