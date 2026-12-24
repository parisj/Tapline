"""Where the history is stored, and how the chain goes on.

    parts/000000000001.json   up to 500 entries, named after the first one
    head.json                 number and hash of the newest entry, and the last position read in Kafka

A part grows until it is full, then the next one begins, so a million events are 2000 objects. The head is written after
the part. Without it, nobody would notice that the last entries were removed.

Every write names the version it replaces, and the storage refuses it when someone else was faster. So two recorders
can never both continue the chain, also when one of them was asleep and does not know that it was replaced.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from src.audit.chain import Entry, Kind
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from src.storage.minio_service import MinioStorageService

logger = get_logger(__name__)

BUCKET = "audit"
HEAD_KEY = "head.json"
PARTS = "parts/"
PART_ENTRIES = 500
_PART_LETTERS = 1_000_000  # a part is written again whenever it grows, so large events fill it earlier
_DAMAGE = "When recording went on here, the end of the log did not match what had been recorded before"


class DamagedError(ValueError):
    """What is stored is not what was written."""


def part_key(first: int) -> str:
    """Name a part, so that the order of the names is the order of the entries."""
    return f"{PARTS}{first:012d}.json"


@dataclass(frozen=True)
class Position:
    """The last message read from a partition. The digest tells whether a topic is still the same one."""

    offset: int
    digest: str


@dataclass(frozen=True)
class Head:
    """The newest entry, and how far Kafka was read."""

    sequence: int
    hash: str | None
    positions: dict[int, Position]


@dataclass(frozen=True)
class Part:
    """Some entries, and how far Kafka was read before them."""

    entries: tuple[Entry, ...]
    positions: dict[int, Position]
    etag: str


def digest(content: str) -> str:
    """Identify a message."""
    return hashlib.sha256(content.encode("utf-8", "surrogateescape")).hexdigest()


def _written(positions: dict[int, Position]) -> dict[str, Any]:
    return {str(partition): asdict(position) for partition, position in positions.items()}


def _read_positions(data: dict[str, Any]) -> dict[int, Position]:
    return {int(partition): Position(**position) for partition, position in data.items()}


def read_head(storage: MinioStorageService) -> tuple[Head | None, str | None]:
    """Return the head and its version. Both are None when there is none.

    Raises:
        DamagedError: It is there and cannot be read

    """
    try:
        data, etag = storage.retrieve_with_etag(storage.buckets[BUCKET], HEAD_KEY)
    except FileNotFoundError:
        return None, None
    try:
        document = json.loads(data)
        return Head(int(document["sequence"]), document["hash"], _read_positions(document["positions"])), etag
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        msg = "The record of the newest entry cannot be read"
        raise DamagedError(msg) from error


def list_parts(storage: MinioStorageService) -> dict[str, str]:
    """Return the version of every part, in the order of the entries. Reads none of them."""
    found = storage.iter_objects(storage.buckets[BUCKET], prefix=PARTS)
    return {item["key"]: item["etag"] for item in sorted(found, key=lambda item: item["key"])}


def read_part(storage: MinioStorageService, key: str) -> Part:
    """Read a part.

    Raises:
        DamagedError: It cannot be read

    """
    data, etag = storage.retrieve_with_etag(storage.buckets[BUCKET], key)
    try:
        document = json.loads(data)
        entries = tuple(Entry.from_dict(entry) for entry in document["entries"])
        part = Part(entries, _read_positions(document["positions"]), etag)
        if not all(isinstance(entry.sequence, int) and isinstance(entry.content, str) for entry in entries):
            raise TypeError
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        msg = f"The object {key} cannot be read"
        raise DamagedError(msg) from error
    if not entries:
        msg = f"The object {key} is empty"
        raise DamagedError(msg)
    return part


class AuditLog:
    """The end of the stored log, for the one who continues it.

    After any error the object is useless: open the log again and read Kafka from ``positions`` on.
    """

    def __init__(self, storage: MinioStorageService, head: Head, head_etag: str | None) -> None:
        self._storage = storage
        self._sequence, self._hash = head.sequence, head.hash
        self.positions = dict(head.positions)
        self._head_etag = head_etag
        self._entries: list[Entry] = []  # of the part that still grows, with those that are not saved yet
        self._letters = 0
        self._key = part_key(self._sequence + 1)
        self._etag: str | None = None
        self._positions_before = dict(self.positions)
        self.unsaved = 0

    @classmethod
    def open(cls, storage: MinioStorageService) -> AuditLog:
        """Find the end of the log, or begin one.

        When the end is not what was recorded, the chain goes on behind it with an entry that says so. Repairing it
        silently would hide what happened.
        """
        try:
            head, head_etag = read_head(storage)
            is_damaged = False
        except DamagedError:
            _, head_etag = storage.retrieve_with_etag(storage.buckets[BUCKET], HEAD_KEY)
            head, is_damaged = None, True
        keys = list(list_parts(storage))
        if not keys and head is None and not is_damaged:
            log = cls(storage, Head(0, None, {}), None)
            log._save_head()  # first of all, so that parts without a head always mean that it was removed
            return log
        if not keys:
            log = cls(storage, head or Head(0, None, {}), head_etag)
            if is_damaged or log._sequence > 0:
                log.note(Kind.DAMAGED, None, _DAMAGE)
            return log
        try:
            part = read_part(storage, keys[-1])
        except DamagedError:
            first = int(keys[-1].removeprefix(PARTS).removesuffix(".json"))  # its entries may have any number up to
            end = Head(first + PART_ENTRIES, None, {})
            log = cls(storage, _later(head, end), head_etag)
            log.note(Kind.DAMAGED, None, _DAMAGE)
            return log
        end = Head(part.entries[-1].sequence, part.entries[-1].hash, _positions_after(part))
        if head is None or not _fits(part.entries, head):
            log = cls(storage, _later(head, end), head_etag)
            log.note(Kind.DAMAGED, None, _DAMAGE)
            return log
        log = cls(storage, end, head_etag)
        log._entries, log._key, log._etag = list(part.entries), keys[-1], part.etag
        log._letters, log._positions_before = sum(len(entry.content) for entry in part.entries), part.positions
        return log

    def add(self, partition: int, offset: int, value: bytes | None) -> None:
        """Take in a message as it is. Whether it is an event is said when the log is checked."""
        content = (value or b"").decode("utf-8", "surrogateescape")
        self._append(Kind.EVENT, partition, offset, content, 0)
        self.positions[partition] = Position(offset, digest(content))

    def note(self, kind: Kind, partition: int | None, text: str, missing: int = 0) -> None:
        """Record that something happened to the log or to the topic."""
        logger.warning("Noted in the history of events: %s", text)
        self._append(kind, partition, None, text, missing)
        if kind is Kind.NEW_TOPIC and partition is not None:
            del self.positions[partition]

    def save(self) -> None:
        """Store what was added.

        Raises:
            ConflictError: Someone else has continued the log, or changed it

        """
        if not self.unsaved:
            return
        entries = [entry.to_dict() for entry in self._entries]
        self._etag = self._put(self._key, self._etag, entries=entries, positions=_written(self._positions_before))
        self._save_head()
        self.unsaved = 0

    def _append(self, kind: Kind, partition: int | None, offset: int | None, content: str, missing: int) -> None:
        if len(self._entries) >= PART_ENTRIES or self._letters >= _PART_LETTERS:
            self.save()
            self._begin_part()
        entry = Entry.create(self._sequence + 1, self._hash, kind, partition, offset, content, missing)
        self._entries.append(entry)
        self._letters += len(content)
        self._sequence, self._hash = entry.sequence, entry.hash
        self.unsaved += 1

    def _begin_part(self) -> None:
        self._entries = []
        self._letters = 0
        self._key = part_key(self._sequence + 1)
        self._etag = None
        self._positions_before = dict(self.positions)

    def _save_head(self) -> None:
        self._head_etag = self._put(
            HEAD_KEY, self._head_etag, sequence=self._sequence, hash=self._hash, positions=_written(self.positions)
        )

    def _put(self, key: str, etag: str | None, **document: Any) -> str:  # noqa: ANN401  anything JSON can hold
        data = json.dumps(document).encode()
        return self._storage.store_if_unchanged(data, self._storage.buckets[BUCKET], key, etag=etag)


def _fits(entries: tuple[Entry, ...], head: Head) -> bool:
    """Whether the last part is whole and has what the head names. It may be ahead: the head is written after it."""
    before = (entries[0].sequence - 1, entries[0].previous)
    for entry in entries:
        if not entry.is_unchanged or (entry.sequence - 1, entry.previous) != before:
            return False
        before = (entry.sequence, entry.hash)
    known = {entry.sequence: entry.hash for entry in entries} | {entries[0].sequence - 1: entries[0].previous}
    return head.sequence in known and known[head.sequence] == head.hash


def _later(head: Head | None, end: Head) -> Head:
    """Take the end that is further, so that no number is used twice."""
    if head is None:
        return end
    return Head(max(head.sequence, end.sequence), head.hash, head.positions)


def _positions_after(part: Part) -> dict[int, Position]:
    positions = dict(part.positions)
    for entry in part.entries:
        if entry.partition is None:
            continue
        if entry.kind == Kind.EVENT and entry.offset is not None:
            positions[entry.partition] = Position(entry.offset, digest(entry.content))
        elif entry.kind == Kind.NEW_TOPIC:
            positions.pop(entry.partition, None)
    return positions
