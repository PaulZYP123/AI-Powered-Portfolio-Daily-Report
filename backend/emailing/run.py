"""Send a digest of new analyses for subscriber watchlists."""

import argparse
import logging
import os
from pathlib import Path

from .delivery_state import open_delivery_state, record_delivery, unsent_results
from .digests import build_digests, format_digest
from .results import Result, load_results
from .ses import SIMULATOR_ADDRESS, SendError, send_email
from .unsubscribe import unsubscribe_url
from .watchlists import load_watchlists

LOG = logging.getLogger("emailing")


def send_digests(digests, database, region, sender):
    sent = skipped = failed = 0
    for address, entries in digests:
        entries = unsent_results(database, address, entries)
        if not entries:
            skipped += 1
            continue
        try:
            message_id = send_email(region, sender, address, format_digest(entries),
                                    unsubscribe_url=unsubscribe_url(address))
        except SendError as exc:
            failed += 1
            LOG.error("Digest %d failed: %s", sent + skipped + failed, exc)
            continue
        record_delivery(database, address, entries)
        LOG.info("SES accepted digest message_id=%s tickers=%d", message_id, len(entries))
        sent += 1
    LOG.info("Digests sent=%d unchanged=%d failed=%d", sent, skipped, failed)
    return int(bool(failed))


def load_digests(recipient=None):
    watchlists = load_watchlists()
    if recipient is not None:
        watchlists = {recipient: watchlists.get(recipient, set())}
    results = load_results()
    digests = list(build_digests(watchlists, results))
    LOG.info("Loaded watchlists=%d recent_tickers=%d matched_digests=%d",
             len(watchlists), len(results), len(digests))
    return digests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Read data and count matched digests (default)")
    mode.add_argument("--simulator", action="store_true", help="Send a synthetic digest to the SES simulator")
    mode.add_argument("--send", action="store_true", help="Send digests to subscriber addresses")
    parser.add_argument("--recipient", help="Restrict digests to this exact watchlist email address")
    parser.add_argument("--region", default="ca-central-1")
    parser.add_argument("--from-address", default=os.getenv("EMAIL_VERIFICATION_SENDER"))
    parser.add_argument("--state-dir", type=Path, default=Path(__file__).resolve().parent / ".state")
    args = parser.parse_args()
    if (args.send or args.simulator) and not args.from_address:
        sender_file = Path(__file__).resolve().parents[1] / ".ses-sender"
        if sender_file.is_file():
            args.from_address = sender_file.read_text().strip()
        if not args.from_address:
            parser.error("Configure a verified SES sender with --from-address")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        if args.send:
            with open_delivery_state(args.state_dir) as database:
                return send_digests(load_digests(args.recipient), database, args.region, args.from_address)
        if args.simulator:
            sample = Result("DEMO", "simulator", "", "neutral", "Synthetic summary for the SES test.")
            message_id = send_email(args.region, args.from_address, SIMULATOR_ADDRESS, format_digest([sample]),
                                    unsubscribe_url=unsubscribe_url(SIMULATOR_ADDRESS))
            LOG.info("SES accepted simulator message_id=%s", message_id)
        else:
            load_digests(args.recipient)
        return 0
    except BlockingIOError:
        LOG.info("An email run is already in progress")
        return 0
    except Exception:
        LOG.exception("Email job failed")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
