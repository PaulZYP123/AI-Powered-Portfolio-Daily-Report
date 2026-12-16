# Daily stock watchlist email

The job reads `user_stocks` and `results` from RDS through the existing read-only PostgreSQL service profiles. It keeps the latest result per ticker from the past 24 hours, matches results to watchlists, and sends one digest per email address through SES v2. Each entry contains the ticker, sentiment, and summary. When unsubscribe is configured, the HTML digest includes an **Unsubscribe** button and the plain-text version includes the same link.

The delivery ledger in `.state/` records result IDs after SES accepts a digest. Results already sent to an address are omitted from later digests, and an address with no new matches receives no email. A local lock prevents overlapping live runs. If SES accepts a message and the process exits before recording it, a later run can send that result again.

## Run a check

From `backend`:

```bash
python3 -m unittest discover -s emailing/tests -v
python3 -m emailing.run --dry-run
python3 -m emailing.run --simulator
```

The dry run reports match counts without sending messages. The simulator sends a synthetic digest to the SES mailbox simulator. For either sending mode, set `EMAIL_VERIFICATION_SENDER`, configure the ignored `backend/.ses-sender` file, or supply `--from-address`. Use a verified SES identity.

## Delivery

Run `python3 -m emailing.run --send --recipient subscriber@example.com` with a verified test recipient. Omitting the recipient sends to all matching watchlists. Configure `STOCK_UNSUBSCRIBE_URL` and `STOCK_UNSUBSCRIBE_SECRET` privately to enable signed unsubscribe links.

## Modules

| File | Responsibility |
| --- | --- |
| `database.py` | Read JSON from the PostgreSQL service profiles |
| `watchlists.py` | Group normalized tickers by email address |
| `results.py` | Query the latest result per ticker within the rolling window |
| `digests.py` | Match results to watchlists and format the email body |
| `ses.py` | Submit a single message to SES v2 |
| `delivery_state.py` | Prevent overlapping runs and track accepted results |
| `run.py` | Coordinate the job and its run modes |
