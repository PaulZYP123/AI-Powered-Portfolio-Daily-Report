"""Store the result IDs that SES has already accepted for each address."""

from contextlib import closing, contextmanager
import fcntl
import sqlite3


@contextmanager
def open_delivery_state(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(sqlite3.connect(directory / "delivery.sqlite3")) as database:
            with database:
                database.execute("""
                    CREATE TABLE IF NOT EXISTS delivered (
                        recipient TEXT NOT NULL,
                        jobid TEXT NOT NULL,
                        result_time TEXT NOT NULL,
                        PRIMARY KEY (recipient, jobid)
                    )
                """)
                database.execute("""
                    DELETE FROM delivered
                    WHERE datetime(result_time) < datetime('now', '-2 days')
                """)
            yield database


def unsent_results(database, address, entries):
    delivered = {
        row[0] for row in database.execute(
            "SELECT jobid FROM delivered WHERE recipient = ?", (address,)
        )
    }
    return [entry for entry in entries if entry.jobid not in delivered]


def record_delivery(database, address, entries):
    with database:
        database.executemany(
            "INSERT INTO delivered (recipient, jobid, result_time) VALUES (?, ?, ?)",
            [(address, entry.jobid, entry.time) for entry in entries],
        )
