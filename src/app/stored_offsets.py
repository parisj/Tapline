"""Which measurements are stored, by their offsets in Kafka.

Windows overlap in the log: a late measurement of 12:00 stands behind the first ones of 12:01. Kafka knows one offset
per partition, the next one to read, and that is the earliest measurement that is not stored. What is stored beyond it
goes into the note that Kafka keeps with every committed offset. Whoever reads the partition next, after a crash or a
rebalance, skips it. So nothing is lost and nothing is counted twice.
"""

from __future__ import annotations

import json
import re
from itertools import pairwise
from typing import TYPE_CHECKING, NamedTuple

from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

logger = get_logger("pipeline.app.stored_offsets")

# Kafka refuses a commit whose note is longer than offset.metadata.max.bytes, 4096 unless configured otherwise.
MAX_NOTE_LENGTH = 3000

_NOTE = re.compile(r"stored:(\d{1,19}):(\d{1,19}(?:,\d{1,19},\d{1,19})*)")

Partition = tuple[str, int]


class Progress(NamedTuple):
    """How far a partition is stored."""

    partition: Partition
    offset: int  # next one to read
    note: str  # what is stored beyond that


class _PartitionOffsets:
    def __init__(self, first: int, note: str) -> None:
        self.next = first
        self.held: set[int] = set()  # read and not stored
        self.ahead = _read_note(note)  # stored by an earlier reader and not seen again yet
        self.committed = Progress(("", 0), first, note)

    def stored_beyond(self, offset: int) -> list[range]:
        """Return what is stored from this offset on, as ranges in ascending order."""
        found: list[range] = []
        start = offset
        for held in sorted(self.held):
            found.append(range(start, held))
            start = held + 1
        found.append(range(start, self.next))
        found += [range(max(known.start, self.next), known.stop) for known in self.ahead]

        merged: list[range] = []
        for stored in filter(None, found):
            if merged and merged[-1].stop == stored.start:
                merged[-1] = range(merged[-1].start, stored.stop)
            else:
                merged.append(stored)
        return merged


class StoredOffsets:
    """Offsets of the partitions this process reads."""

    def __init__(self) -> None:
        self._partitions: dict[Partition, _PartitionOffsets] = {}
        self._changed = False
        self.held = 0  # measurements read and not stored
        self.is_scattered = False  # a note did not fit, so a crash now could count something twice

    def __contains__(self, partition: Partition) -> bool:
        return partition in self._partitions

    def start(self, partition: Partition, offset: int, note: str) -> None:
        """Begin a partition with its first message and the note Kafka kept for it."""
        self._partitions[partition] = _PartitionOffsets(offset, note)

    def read(self, partition: Partition, offset: int) -> bool:
        """Remember that a message was read. Return False when an earlier reader has stored it."""
        offsets = self._partitions[partition]
        offsets.next = max(offsets.next, offset + 1)
        return not any(offset in stored for stored in offsets.ahead)

    def hold(self, partition: Partition, offset: int) -> None:
        """Remember that this message is a measurement which waits to be stored."""
        self._partitions[partition].held.add(offset)
        self.held += 1

    def release(self, stored: Mapping[Partition, Iterable[int]]) -> None:
        """Remember that these measurements are stored."""
        for partition, offsets in stored.items():
            held = self._partitions[partition].held
            before = len(held)
            held.difference_update(offsets)
            self.held -= before - len(held)
        self._changed = True

    def due(self) -> list[Progress]:
        """Return what is to be committed since the last `confirm`."""
        if not self._changed:
            return []
        self.is_scattered = False
        found: list[Progress] = []
        for partition, offsets in self._partitions.items():
            offsets.ahead = [stored for stored in offsets.ahead if stored.stop > offsets.next]
            following = min(offsets.held, default=offsets.next)
            note = self._note(offsets.stored_beyond(following))
            if (following, note) != offsets.committed[1:]:
                found.append(Progress(partition, following, note))
        return found

    def confirm(self, committed: list[Progress]) -> None:
        """Remember what Kafka has, or what somebody else takes care of."""
        for progress in committed:
            self._partitions[progress.partition].committed = progress
        self._changed = False

    def clear(self) -> None:
        """Forget all partitions, because somebody else may read them now."""
        self._partitions.clear()
        self.held = 0
        self._changed = self.is_scattered = False

    def _note(self, stored: list[range]) -> str:
        note = _write_note(stored)
        if len(note) > MAX_NOTE_LENGTH:
            self.is_scattered = True
            # The beginning still saves most of the repetition.
            while len(note) > MAX_NOTE_LENGTH:
                stored = stored[: len(stored) // 2]
                note = _write_note(stored)
        return note


def document_identity(offsets: Mapping[Partition, list[int]], event_id: str | None) -> str:
    """Name a stored group of measurements by the first one of every partition.

    A process that ends between storing and committing reads the same measurements again. The first ones are the same,
    so the group replaces its document. Partitions are committed one by one, so all of them have to be the same:
    otherwise a group with measurements of one partition would replace one with measurements of two.
    """
    return json.dumps([event_id, sorted([*partition, found[0]] for partition, found in offsets.items())])


def _write_note(stored: list[range]) -> str:
    """Write ranges as the first offset and lengths: stored, not stored, stored and so on."""
    if not stored:
        return ""
    lengths = [len(stored[0])]
    for before, after in pairwise(stored):
        lengths += [after.start - before.stop, len(after)]
    return f"stored:{stored[0].start}:{','.join(map(str, lengths))}"


def _read_note(note: str) -> list[range]:
    if not note:
        return []
    found = _NOTE.fullmatch(note)
    if found is None:
        logger.warning("Ignored a note at a committed offset that is not from here: %.100r", note)
        return []
    position = int(found[1])
    stored: list[range] = []
    for index, length in enumerate(map(int, found[2].split(","))):
        if index % 2 == 0:
            stored.append(range(position, position + length))
        position += length
    return stored
