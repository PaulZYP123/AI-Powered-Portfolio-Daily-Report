"""Submit a verification email through SES without exposing the link in argv."""

import json
import logging
import os
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile


LOG = logging.getLogger(__name__)


def send_verification_email(recipient, url):
    body = (f'Open this link to verify your email and manage your stock subscriptions:\n\n{url}\n\n'
            'This link expires in 30 minutes and can only be used once. '
            'If you did not request it, you can ignore this email.')
    sender = os.getenv('EMAIL_VERIFICATION_SENDER')
    if not sender:
        try:
            sender = (Path(__file__).resolve().parents[1] / '.ses-sender').read_text().strip()
        except OSError:
            LOG.error('Configure EMAIL_VERIFICATION_SENDER before sending verification links')
            return False
    payload = {
        'FromEmailAddress': sender,
        'Destination': {'ToAddresses': [recipient]},
        'Content': {'Simple': {
            'Subject': {'Data': 'Verify your email for Portfolio News Daily Report', 'Charset': 'UTF-8'},
            'Body': {'Text': {'Data': body, 'Charset': 'UTF-8'}},
        }},
    }
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8') as request:
            json.dump(payload, request)
            request.flush()
            result = subprocess.run(
                ['/usr/bin/aws', 'sesv2', 'send-email', '--region',
                 os.environ.get('EMAIL_VERIFICATION_REGION', 'ca-central-1'),
                 '--cli-input-json', f'file://{request.name}', '--no-cli-pager',
                 '--cli-connect-timeout', '5', '--cli-read-timeout', '12'],
                capture_output=True, timeout=20, env=dict(os.environ, AWS_MAX_ATTEMPTS='1'),
            )
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.warning('Verification email request failed (%s)', type(exc).__name__)
        return False
    if result.returncode:
        LOG.warning('SES rejected verification email (exit %s)', result.returncode)
    return result.returncode == 0
