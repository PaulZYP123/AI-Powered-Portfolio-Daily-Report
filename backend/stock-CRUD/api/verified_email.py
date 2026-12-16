"""Authenticate subscription requests through the email verification service."""

from http.client import HTTPConnection, HTTPException as HTTPProtocolError
import json
import os
import re
from urllib.parse import urlsplit

from fastapi import HTTPException, Request


COOKIE = '__Secure-portfolio-subscriber'


def authorize_browser(request: Request):
    if request.method != 'GET':
        url = urlsplit(os.environ.get('STOCK_UNSUBSCRIBE_URL', ''))
        if url.scheme != 'https' or not url.netloc:
            raise HTTPException(503, 'Subscription management is unavailable.')
        if request.headers.get('origin') != f'{url.scheme}://{url.netloc}':
            raise HTTPException(403, 'Use the subscription management page to make changes.')

    session = request.cookies.get(COOKIE, '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', session):
        raise HTTPException(401, 'Verify your email to continue.')

    connection = HTTPConnection('127.0.0.1', 8082, timeout=2)
    try:
        connection.request('GET', '/manage/session', headers={'Cookie': f'{COOKIE}={session}'})
        response = connection.getresponse()
        if response.status == 401:
            raise HTTPException(401, 'Verify your email to continue.')
        if response.status == 200:
            result = json.loads(response.read(1024))
            if isinstance(result, dict) and isinstance(result.get('email'), str) and result['email']:
                return result['email']
    except (OSError, HTTPProtocolError, ValueError) as exc:
        raise HTTPException(503, 'Email sign-in is unavailable.') from exc
    finally:
        connection.close()
    raise HTTPException(503, 'Email sign-in is unavailable.')
