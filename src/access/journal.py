"""The log: who changed what, when, from which value to which. Entries are added and never changed."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from collections.abc import Callable

    from src.access.store import Connection, Store

Kind = Literal["setting", "user", "access", "log"]
MAX_ENTRIES = 200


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
        database.execute(
            "INSERT INTO log (at, kind, action, actor, via, subject, place, before, after, reason, detail, address)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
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
            ),
        )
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
        return [Entry(**{**dict(row), "before": _load(row["before"]), "after": _load(row["after"])}) for row in rows]


def _dump(value: object) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False, default=str)


def _load(text: str | None) -> Any:  # noqa: ANN401  a setting can have any type
    return None if text is None else json.loads(text)
