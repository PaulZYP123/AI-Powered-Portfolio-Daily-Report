from datetime import datetime, timezone
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from emailing.delivery_state import open_delivery_state
from emailing.digests import build_digests, format_digest
from emailing.results import Result
from emailing.run import send_digests
from emailing.ses import SendError
from emailing.unsubscribe import unsubscribe_address


class EmailingTests(unittest.TestCase):
    def setUp(self):
        timestamp = datetime.now(timezone.utc).isoformat()
        self.apple = Result("AAPL", "a1", timestamp,
                            "positive", "Revenue rose.")
        self.microsoft = Result("MSFT", "m1", timestamp,
                                "neutral", "Guidance held steady.")

    def test_digest_only_contains_matching_tickers_in_order(self):
        digests = list(build_digests(
            {"a@example.com": {"MSFT", "AAPL"}, "b@example.com": {"NVDA"}},
            {"MSFT": self.microsoft, "AAPL": self.apple},
        ))

        self.assertEqual(len(digests), 1)
        self.assertEqual(digests[0][0], "a@example.com")
        self.assertEqual(
            format_digest(digests[0][1]),
            "1. AAPL: (positive) Revenue rose.\n\n2. MSFT: (neutral) Guidance held steady.",
        )

    @patch("emailing.run.send_email")
    def test_only_failed_address_and_new_results_are_retried(self, send):
        send.side_effect = [SendError("ThrottlingException"), "accepted-1", "accepted-2", "accepted-3"]
        watchlists = {"a@example.com": {"AAPL"}, "b@example.com": {"AAPL", "MSFT"}}

        with TemporaryDirectory() as path:
            with open_delivery_state(Path(path)) as database:
                with self.assertLogs("emailing", level="ERROR"):
                    result = send_digests(build_digests(watchlists, {"AAPL": self.apple}),
                                          database, "ca-central-1", "digest@example.com")
                self.assertEqual(result, 1)
            with open_delivery_state(Path(path)) as database:
                results = {"AAPL": self.apple, "MSFT": self.microsoft}
                self.assertEqual(send_digests(build_digests(watchlists, results), database,
                                              "ca-central-1", "digest@example.com"), 0)
                self.assertEqual(send_digests(build_digests(watchlists, results), database,
                                              "ca-central-1", "digest@example.com"), 0)

        self.assertEqual(
            [call.args[2:] for call in send.call_args_list],
            [
                ("a@example.com", "1. AAPL: (positive) Revenue rose."),
                ("b@example.com", "1. AAPL: (positive) Revenue rose."),
                ("a@example.com", "1. AAPL: (positive) Revenue rose."),
                ("b@example.com", "1. MSFT: (neutral) Guidance held steady."),
            ],
        )

    @patch.dict("os.environ", STOCK_UNSUBSCRIBE_URL="https://digest.example.com/unsubscribe",
                STOCK_UNSUBSCRIBE_SECRET="test-signing-key")
    @patch("emailing.ses.subprocess.run")
    def test_ses_digest_contains_recipient_unsubscribe_link(self, run_aws):
        def capture_request(args, **kwargs):
            path = args[args.index("--cli-input-json") + 1].removeprefix("file://")
            self.email_request = json.loads(Path(path).read_text())
            return CompletedProcess(args, 0, stdout='{"MessageId": "accepted"}')

        run_aws.side_effect = capture_request
        recipient = "alice+stocks@example.com"
        result = Result("AAPL", "a1", "", "neutral", "Price < earnings & growth")
        with TemporaryDirectory() as path, open_delivery_state(Path(path)) as database:
            self.assertEqual(send_digests([(recipient, [result])], database,
                                          "ca-central-1", "digest@example.com"), 0)

        body = self.email_request["Content"]["Simple"]["Body"]
        url = body["Text"]["Data"].split("Unsubscribe: ")[1]
        token = parse_qs(urlsplit(url).query)["token"][0]
        self.assertEqual(unsubscribe_address(token, "test-signing-key"), recipient)
        self.assertIn(f'href="{url}"', body["Html"]["Data"])
        self.assertIn("Price &lt; earnings &amp; growth", body["Html"]["Data"])


if __name__ == "__main__":
    unittest.main()
