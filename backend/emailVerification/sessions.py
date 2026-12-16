"""One-use email verification links and revocable browser sessions."""

from contextlib import closing, contextmanager
from hashlib import sha256
import os
from pathlib import Path
import secrets
import sqlite3
from time import time

LINK_SECONDS = 30 * 60
SESSION_SECONDS = 7 * 24 * 60 * 60
COOKIE = '__Secure-portfolio-subscriber'
DATABASE = Path(os.environ.get('STATE_DIRECTORY', '/var/lib/stock-subscription')) / 'browser-sessions.sqlite3'


@contextmanager
def session_store():
    with closing(sqlite3.connect(DATABASE)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS subscriber_credentials ('
                   'kind TEXT NOT NULL, digest TEXT PRIMARY KEY, email TEXT NOT NULL, expires INTEGER NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS subscriber_mail_requests ('
                   'recipient TEXT NOT NULL, client TEXT NOT NULL, sent_at INTEGER NOT NULL)')
        yield db


def digest(value):
    return sha256(value.encode()).hexdigest()


def issue_link(email, client):
    token = secrets.token_urlsafe(32)
    now = int(time())
    with session_store() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM subscriber_credentials WHERE expires <= ?', (now,))
        db.execute('DELETE FROM subscriber_mail_requests WHERE sent_at <= ?', (now - 3600,))
        recipient, client = digest(email.casefold()), digest(client)
        total, by_client, by_email, last_minute = db.execute(
            'SELECT count(*), count(*) FILTER (WHERE client = ?), count(*) FILTER (WHERE recipient = ?), '
            'count(*) FILTER (WHERE recipient = ? AND sent_at > ?) FROM subscriber_mail_requests',
            (client, recipient, recipient, now - 60),
        ).fetchone()
        if total >= 120 or by_client >= 20 or by_email >= 5 or last_minute:
            return None
        db.execute('INSERT INTO subscriber_mail_requests VALUES (?, ?, ?)', (recipient, client, now))
        db.execute('INSERT INTO subscriber_credentials VALUES (?, ?, ?, ?)',
                   ('link', digest(token), email, now + LINK_SECONDS))
    return token


def redeem_link(token):
    now = int(time())
    with session_store() as db:
        row = db.execute('DELETE FROM subscriber_credentials WHERE kind = ? AND digest = ? AND expires > ? '
                         'RETURNING email', ('link', digest(token), now)).fetchone()
        if row is None:
            return None
        session = secrets.token_urlsafe(32)
        db.execute('INSERT INTO subscriber_credentials VALUES (?, ?, ?, ?)',
                   ('session', digest(session), row[0], now + SESSION_SECONDS))
    return session


def session_email(session):
    if not session or len(session) != 43:
        return None
    with session_store() as db:
        row = db.execute('SELECT email FROM subscriber_credentials WHERE kind = ? AND digest = ? AND expires > ?',
                         ('session', digest(session), int(time()))).fetchone()
    return row[0] if row else None


def revoke_session(session):
    with session_store() as db:
        db.execute('DELETE FROM subscriber_credentials WHERE kind = ? AND digest = ?', ('session', digest(session)))


def revoke_link(token):
    with session_store() as db:
        db.execute('DELETE FROM subscriber_credentials WHERE kind = ? AND digest = ?', ('link', digest(token)))
