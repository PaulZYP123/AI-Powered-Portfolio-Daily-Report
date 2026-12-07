"""Sign and verify links scoped to a single watchlist email address."""

import base64
import binascii
import hmac
import os
from urllib.parse import urlencode, urlsplit


def _signature(recipient, secret):
    return hmac.digest(secret.encode(), recipient.encode(), "sha256").hex()


def unsubscribe_url(address):
    url = os.environ.get("STOCK_UNSUBSCRIBE_URL", "")
    secret = os.environ.get("STOCK_UNSUBSCRIBE_SECRET", "")
    if not url or not secret:
        return None
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username is not None or parts.query or parts.fragment:
        raise ValueError("STOCK_UNSUBSCRIBE_URL must be the public HTTPS endpoint without a query or fragment")
    recipient = base64.urlsafe_b64encode(address.encode()).decode().rstrip("=")
    token = f"{recipient}.{_signature(recipient, secret)}"
    return f"{url}?{urlencode({'token': token})}"


def unsubscribe_address(token, secret):
    if not token.isascii() or len(token) > 2048:
        return None
    recipient, separator, signature = token.partition(".")
    if not recipient or not separator or not hmac.compare_digest(signature, _signature(recipient, secret)):
        return None
    try:
        return base64.urlsafe_b64decode(recipient + "=" * (-len(recipient) % 4)).decode()
    except (binascii.Error, UnicodeError):
        return None
