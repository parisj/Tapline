"""The log: who changed what, when, from which value to which. Entries are added and never changed.

Every entry has a hash over its content and the hash of the one before, so a changed, removed or added entry is noticed.
Whoever can write the database can compute all hashes anew. The newest one is shown so that it can be noted elsewhere.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from collections.abc import Callable

    from src.access.store import Connection, Store

Kind = Literal["setting", "user", "access", "log"]
MAX_ENTRIES = 200
_MOST_PROBLEMS = 20
_AT_ONCE = 1000
_COLUMNS = (
    "id",
    "at",
    "kind",
    "action",
    "actor",
    "via",
    "subject",
    "place",
    "before",
    "after",
    "reason",
    "detail",
    "address",
)


@dataclass(frozen=True)
class Entry:
    """One line of the log."""

    id: int
    at: float
    kind: str
    action: str
    actor: str
    via: str | None  # the access key, when a program did it for the actor
    subject: str | None
    place: str | None  # the file of a setting
    before: Any
    after: Any
    reason: str | None
    detail: str | None  # the changed lines of code
    address: str | None


@dataclass(frozen=True)
class Verified:
    """What is known about the log.

    status: valid, invalid, no_entries, or not_covered when all entries are older than the chain
    """

    status: str
    entries: int
    old_entries: int
    newest_at: str | None
    newest_hash: str | None
    problems: list[str]


class Journal:
    """Adds to the log and reads it."""

    def __init__(self, store: Store, now: Callable[[], float] = time.time) -> None:
        self.store = store
        self._now = now

    def add(  # an entry has that many parts
        self,
        database: Connection,
        kind: Kind,
        action: str,
        actor: str,
        subject: str | None = None,
        *,
        place: str | None = None,
        before: object = None,
        after: object = None,
        reason: str | None = None,
        address: str | None = None,
        via: str | None = None,
        detail: str | None = None,
    ) -> None:
        """Add an entry inside of the change it describes, so that there is never one without the other."""
        # The transaction lets nobody else add an entry between reading the newest one and writing this one.
        [newest, previous] = database.execute("SELECT newest, hash FROM log_chain").fetchone()
        values = (
            newest + 1,
            self._now(),
            kind,
            action,
            actor,
            via,
            subject,
            place,
            _dump(before),
            _dump(after),
            reason or None,
            detail,
            address,
        )
        own = _hash(_salt(database), previous, values)
        database.execute(
            "INSERT INTO log (id, at, kind, action, actor, via, subject, place, before, after, reason, detail, address,"
            " previous_hash, hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (*values, previous, own),
        )
        database.execute("UPDATE log_chain SET newest = ?, hash = ?", (newest + 1, own))
        # %r, so that a line break in a value cannot fake a line of the application log
        message = "Change log: %s by %r: %r %r (%r -> %r)"
        database.messages.append((message, action, actor, subject, place, before, after))

    def entries(self, kinds: tuple[Kind, ...] = (), before: int | None = None, limit: int = MAX_ENTRIES) -> list[Entry]:
        """Return entries of these kinds, or of all, the newest first. ``before`` continues after that entry."""
        chosen = json.dumps(kinds)
        with self.store.read() as database:
            rows = database.execute(
                "SELECT * FROM log WHERE (:all OR kind IN (SELECT value FROM json_each(:kinds)))"
                " AND (:before IS NULL OR id < :before) ORDER BY id DESC LIMIT :limit",
                {"all": not kinds, "kinds": chosen, "before": before, "limit": min(limit, MAX_ENTRIES)},
            ).fetchall()
        shown = [{name: row[name] for name in _COLUMNS} for row in rows]
        return [Entry(**{**row, "before": _load(row["before"]), "after": _load(row["after"])}) for row in shown]

    def verify(self) -> Verified:
        """Walk through all entries and compute every hash again."""
        with self.store.read() as database:
            [begins_after, newest, newest_hash] = database.execute("SELECT * FROM log_chain").fetchone()
            salt = _salt(database)
        problems: list[str] = []
        entries = old = last = 0
        last_at = previous = None
        while True:
            with self.store.read() as database:  # in pieces, so that others can sign in and save meanwhile
                rows = database.execute(
                    "SELECT * FROM log WHERE id > ? AND id <= ? ORDER BY id LIMIT ?", (last, newest, _AT_ONCE)
                ).fetchall()
            for row in rows:
                entries, last, last_at = entries + 1, row["id"], row["at"]
                if last <= begins_after:
                    old += 1
                    continue
                if row["hash"] != _hash(salt, row["previous_hash"], tuple(row[name] for name in _COLUMNS)):
                    problems.append(f"Entry {last} was changed")
                if row["previous_hash"] != previous:
                    problems.append(f"Entry {last} does not follow the one before it")
                previous = row["hash"]
            if len(rows) < _AT_ONCE:
                break
        if newest > begins_after and (last != newest or previous != newest_hash):
            problems.append(f"Entry {newest}, the newest one, is missing or was replaced")
        if problems:
            status = "invalid"
        elif not entries:
            status = "no_entries"
        else:
            status = "not_covered" if old == entries else "valid"
        if len(problems) > _MOST_PROBLEMS:
            problems = [*problems[:_MOST_PROBLEMS], f"And {len(problems) - _MOST_PROBLEMS} more"]
        return Verified(status, entries, old, _iso(last_at), newest_hash, problems)


def _salt(database: Connection) -> str:
    [salt] = database.execute("SELECT value FROM salt").fetchone()
    return str(salt)


def _hash(salt: str, previous: str | None, values: tuple[Any, ...]) -> str:
    """Hash an entry. The newest hash is shown to people who may not read who signed in.

    Without the salt they could try out names and addresses until the hash fits.
    """
    return hashlib.sha256(json.dumps([salt, previous, *values], default=repr).encode()).hexdigest()


def _iso(at: object) -> str | None:
    """Return a time with its zone, or None for what is no time because somebody changed it."""
    return datetime.fromtimestamp(at, UTC).isoformat() if isinstance(at, int | float) else None


def _dump(value: object) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False, default=str)


def _load(text: str | None) -> Any:  # noqa: ANN401  a setting can have any type
    return None if text is None else json.loads(text)
