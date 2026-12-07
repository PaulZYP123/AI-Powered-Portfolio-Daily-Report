"""Submit an individual digest email through Amazon SES v2."""

from html import escape
import json
import os
import re
import subprocess
from tempfile import NamedTemporaryFile

SIMULATOR_ADDRESS = "success@simulator.amazonses.com"
SUBJECT = "Stock watchlist update"


class SendError(RuntimeError):
    pass


def send_email(region, sender, recipient, body, *, unsubscribe_url=None):
    message_body = {"Text": {"Data": body, "Charset": "UTF-8"}}
    if unsubscribe_url:
        message_body["Text"]["Data"] += f"\n\nUnsubscribe: {unsubscribe_url}"
        paragraphs = "".join(f"<p>{escape(paragraph)}</p>" for paragraph in body.split("\n\n"))
        button = (
            f'<a href="{escape(unsubscribe_url, quote=True)}" '
            'style="display:inline-block;padding:10px 16px;background:#243b53;color:#fff;'
            'border-radius:4px;text-decoration:none;">Unsubscribe</a>'
        )
        message_body["Html"] = {"Data": f"<html><body>{paragraphs}<p>{button}</p></body></html>",
                                "Charset": "UTF-8"}
    request = {
        "FromEmailAddress": sender,
        "Destination": {"ToAddresses": [recipient]},
        "Content": {"Simple": {
            "Subject": {"Data": SUBJECT, "Charset": "UTF-8"},
            "Body": message_body,
        }},
    }
    try:
        # Keep recipient and message contents out of the process arguments.
        with NamedTemporaryFile(mode="w", encoding="utf-8") as payload:
            json.dump(request, payload)
            payload.flush()
            completed = subprocess.run(
                ["/usr/bin/aws", "sesv2", "send-email", "--region", region,
                 "--cli-input-json", f"file://{payload.name}", "--output", "json", "--no-cli-pager",
                 "--cli-connect-timeout", "10", "--cli-read-timeout", "20"],
                capture_output=True, text=True, timeout=40,
                env=dict(os.environ, AWS_MAX_ATTEMPTS="1"),
            )
    except subprocess.TimeoutExpired as exc:
        raise SendError("SES request timed out") from exc
    if completed.returncode:
        # SES errors can include subscriber addresses. Log just the AWS error code.
        error = re.search(r"An error occurred \(([\w.]+)\)", completed.stderr)
        code = error.group(1) if error else f"AWS CLI exited {completed.returncode}"
        raise SendError(code)
    try:
        message_id = json.loads(completed.stdout)["MessageId"]
    except (ValueError, KeyError, TypeError) as exc:
        raise SendError("SES response did not include a message ID") from exc
    if not message_id:
        raise SendError("SES response did not include a message ID")
    return message_id
