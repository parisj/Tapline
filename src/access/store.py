"""The database of the dashboard: users, sessions and the log. One SQLite file, readable by its owner only."""

from __future__ import annotations

import os
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

logger = get_logger(__name__)

FILE = "dashboard.db"
_VERSION = 3
_WAIT_SECONDS = 10.0

SCHEMA_2 = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    role TEXT NOT NULL CHECK (role IN ('viewer', 'editor', 'developer', 'admin')),
    password_hash TEXT NOT NULL,
    must_change_password INTEGER NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    signed_in_at REAL
);
CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    used_at REAL NOT NULL
);
CREATE TABLE keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key_hash TEXT NOT NULL UNIQUE,
    user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    created_at REAL NOT NULL,
    ends_at REAL NOT NULL,
    used_at REAL
);
CREATE TABLE log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    kind TEXT NOT NULL,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    via TEXT,
    subject TEXT,
    place TEXT,
    before TEXT,
    after TEXT,
    reason TEXT,
    detail TEXT,
    address TEXT
);
CREATE TRIGGER log_is_not_changed BEFORE UPDATE ON log BEGIN SELECT RAISE(ABORT, 'The log is final'); END;
CREATE TRIGGER log_is_not_deleted BEFORE DELETE ON log BEGIN SELECT RAISE(ABORT, 'The log is final'); END;
CREATE TABLE known_settings (
    file TEXT NOT NULL,
    name TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (file, name)
);
CREATE TABLE salt (value TEXT NOT NULL);
"""
# Makes the log a chain, see journal.py. Entries from before have no hash. The last statement notes where the chain
# begins, so that nobody can pass off a later entry as one of those.
_TO_3 = """
ALTER TABLE log ADD COLUMN previous_hash TEXT;
ALTER TABLE log ADD COLUMN hash TEXT;
CREATE TABLE log_chain (begins_after INTEGER NOT NULL, newest INTEGER NOT NULL, hash TEXT);
INSERT INTO log_chain SELECT COALESCE(MAX(id), 0), COALESCE(MAX(id), 0), NULL FROM log;
"""


class Connection(sqlite3.Connection):
    """Keeps what the application log should say until it has really happened."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401  passed on
        super().__init__(*args, **kwargs)
        self.messages: list[tuple[Any, ...]] = []


def data_directory() -> Path:
    """Return where Tapline keeps what must not be lost: in TAPLINE_DATA_DIR, otherwise in ``data``."""
    return Path(os.getenv("TAPLINE_DATA_DIR") or "data")


def default_path() -> Path:
    """Return where the database is."""
    return data_directory() / FILE


class Store:
    """One connection for the whole process, used by one thread at a time. The command line opens its own.

    A connection per request would be simpler, but SQLite 3.51.1 can stop for ever when one thread opens a database
    while another one closes it.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.touch(mode=0o600)
        path.chmod(0o600)
        self._lock = threading.RLock()
        self._database = sqlite3.connect(
            path, timeout=_WAIT_SECONDS, isolation_level=None, factory=Connection, check_same_thread=False
        )
        self._database.row_factory = sqlite3.Row
        self._database.execute("PRAGMA foreign_keys = ON")
        self._database.execute("PRAGMA recursive_triggers = ON")  # so that replacing an entry counts as deleting it
        self._database.execute("PRAGMA journal_mode = WAL")  # A backup that reads does not hold up a change.
        with self.write() as database:
            [version] = database.execute("PRAGMA user_version").fetchone()
            if version == 0:
                for statement in _statements(SCHEMA_2):
                    database.execute(statement)
                database.execute("INSERT INTO salt VALUES (?)", (secrets.token_hex(16),))
            if version in {0, 2}:
                for statement in _statements(_TO_3):
                    database.execute(statement)
                database.execute(f"PRAGMA user_version = {_VERSION}")
            elif version != _VERSION:
                msg = f"{path} was written by another version of Tapline (format {version}, not {_VERSION})"
                raise ValueError(msg)

    def close(self) -> None:
        """Close the database. Nothing can be read or written afterwards."""
        with self._lock:
            self._database.close()

    @contextmanager
    def read(self) -> Iterator[Connection]:
        """Use the database for reading."""
        with self._lock:
            yield self._database

    @contextmanager
    def write(self, undo: Callable[[], None] | None = None) -> Iterator[Connection]:
        """Do several changes as one. Others wait meanwhile, and an exception undoes everything.

        ``undo`` takes back what was done outside of the database, while the others still wait.
        """
        with self._lock:
            database = self._database
            database.messages.clear()
            database.execute("BEGIN IMMEDIATE")
            try:
                yield database
                database.execute("COMMIT")
            except BaseException:
                try:
                    if undo:
                        undo()
                finally:
                    if database.in_transaction:
                        database.execute("ROLLBACK")
                raise
            for message, *values in database.messages:
                logger.info(message, *values)


def _statements(script: str) -> Iterator[str]:
    """Split a script. ``executescript`` would end the transaction."""
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            yield statement
            statement = ""
