"""The stored history as a chain: every entry has a hash over all its fields and names the hash of the one before.

The chain is made by whoever stores the events, not by those who publish them. Any number of processes and threads can
publish at the same time, and none knows what the others do. Kafka puts their events into one order, and the recorder
(``src/app/audit_recorder.py``) turns this order into one chain for all sources. A producer that is killed or starts
again leaves no trace in it.

What this shows: an entry that was changed, removed, added or moved, also the first (the chain starts with entry 1) and
the last one (``log.py`` keeps the number and the hash of the newest entry in an object of its own). What it cannot
show: that someone who may write everything has written a whole new chain. That would need signatures with a key this
person does not have.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, fields
from enum import StrEnum
from typing import Any

from src.domain.events import HASH_OF_PAYLOAD, HASH_VERSION, compute_content_hash, compute_event_hash


class Kind(StrEnum):
    """What an entry is about."""

    EVENT = "event"
    MISSING = "missing"  # events Kafka had deleted before they were stored
    NEW_TOPIC = "new_topic"  # the topic was created anew, so its positions start again
    DAMAGED = "damaged"  # the recorder found the end of the log changed when it went on


@dataclass(frozen=True)
class Entry:
    """One step of the chain."""

    sequence: int
    previous: str | None
    kind: Kind
    partition: int | None
    offset: int | None
    content: str  # an event exactly as it was in Kafka, otherwise a sentence that says what happened
    missing: int
    hash: str

    @classmethod
    def create(
        cls,
        sequence: int,
        previous: str | None,
        kind: Kind,
        partition: int | None,
        offset: int | None,
        content: str,
        missing: int = 0,
    ) -> Entry:
        """Make an entry with its hash."""
        given = (sequence, previous, kind, partition, offset, content, missing)
        return cls(*given, hash=_hash(given))

    @property
    def is_unchanged(self) -> bool:
        """Whether the hash fits to the other fields."""
        return self.hash == _hash(tuple(getattr(self, field.name) for field in fields(self) if field.name != "hash"))

    def to_dict(self) -> dict[str, Any]:
        """Return what is stored."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Entry:
        """Read a stored entry as it is, right or wrong. Raises when a field is missing or was added."""
        return cls(**data)


def _hash(values: tuple[Any, ...]) -> str:
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def problem_of_event(content: str) -> tuple[dict[str, Any], str | None]:
    """Read an event and say what is wrong with it, if anything.

    Events from before version 2 of the hash are accepted for what they are: their hash covers the payload only.
    """
    try:
        event = json.loads(content)
        expected = compute_content_hash(event["payload"]) if is_old(event) else compute_event_hash(event)
        if event.get("hash_version", HASH_OF_PAYLOAD) not in {HASH_OF_PAYLOAD, HASH_VERSION}:
            return event, "has a hash this version of Tapline does not know"
        if event["content_hash"] != expected:
            return event, "is an event that was changed before it was stored: its hash does not fit"
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {}, "is not an event"
    return event, None


def is_old(event: dict[str, Any]) -> bool:
    """Whether the hash of an event covers its payload only."""
    return bool(event.get("hash_version", HASH_OF_PAYLOAD) == HASH_OF_PAYLOAD)
