"""Read JSON rows through the existing read-only PostgreSQL service profiles."""

import json
import os
import subprocess


def read_rows(service, query):
    env = dict(os.environ, PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=30000")
    completed = subprocess.run(
        ["/usr/bin/psql", "-X", "-qAtw", "-v", "ON_ERROR_STOP=1",
         "--dbname", f"service={service}", "--command", query],
        env=env, capture_output=True, text=True, timeout=45,
    )
    if completed.returncode:
        raise RuntimeError(f"PostgreSQL service {service}: {completed.stderr.strip()}")
    return json.loads(completed.stdout)
