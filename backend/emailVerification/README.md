# Email verification service

This service sends one-use sign-in links through Amazon SES, issues browser sessions, and resolves those sessions to a verified email address. It has its own systemd unit, Python environment, and SQLite state. It uses no stock, results, or scheduler database credentials.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/manage/email` | Request a sign-in link for an email address |
| POST | `/manage/session` | Redeem a sign-in link and set a secure session cookie |
| GET | `/manage/session` | Return the verified email for the session cookie |
| DELETE | `/manage/session` | Revoke the session and clear its cookie |

The link expires after 30 minutes. The session expires after seven days and can be revoked by signing out. Session and link tokens are stored as hashes. Verification requests are rate limited, and browser writes require the configured origin.

Install the dependencies in this folder's `.venv` with `python3.11 -m venv .venv` followed by `.venv/bin/pip install -r requirements.txt`. Set `EMAIL_VERIFICATION_ORIGIN` to the frontend origin and `EMAIL_VERIFICATION_SENDER` to a verified SES address. The ignored file `backend/.ses-sender` provides a fallback. Set `EMAIL_VERIFICATION_REGION` to the SES region. Keep session storage private and persistent.
