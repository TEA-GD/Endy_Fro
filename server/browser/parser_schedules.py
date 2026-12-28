"""Shared schedule state for the portal and the unprivileged parser worker."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3

PARSERS = {
    "KSCeventsparser": "Kaspersky Security Center",
    "mikrotik": "MikroTik",
    "cef": "2FA",
    "agent_archive": "Watcher Agent",
}
INTERVALS = (0, 1, 5, 10, 15, 30, 60, 240, 1440)


@contextmanager
def schedule_db(path, *, create=False):
    uri = Path(path).resolve().as_uri() + ("?mode=rwc" if create else "?mode=rw")
    connection = sqlite3.connect(uri, uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize(connection, modules):
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS schedules (
            module TEXT PRIMARY KEY, minutes INTEGER NOT NULL DEFAULT 0,
            requested INTEGER NOT NULL DEFAULT 0, handled INTEGER NOT NULL DEFAULT 0,
            finished REAL, status TEXT
        );
        CREATE TABLE IF NOT EXISTS checkpoints (
            module TEXT NOT NULL, path TEXT NOT NULL, device INTEGER NOT NULL,
            inode INTEGER NOT NULL, offset INTEGER NOT NULL, anchor BLOB NOT NULL,
            PRIMARY KEY (module, path)
        );
    """)
    for module in modules:
        connection.execute("INSERT OR IGNORE INTO schedules (module) VALUES (?)", (module,))
    for row in connection.execute("SELECT module FROM schedules").fetchall():
        if row["module"] not in modules:
            connection.execute("DELETE FROM schedules WHERE module = ?", (row["module"],))
