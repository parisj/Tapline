"""Checks the stored history without reading everything each time.

A part that was checked is read again when the storage reports another version of it, and otherwise after a day. How the
parts fit together, and to the newest entry, is checked every time.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from src.audit.chain import Kind, is_old, problem_of_event
from src.audit.log import DamagedError, Head, list_parts, read_head, read_part
from src.audit.one_at_a_time import OneAtATime

if TYPE_CHECKING:
    from collections.abc import Callable

    from src.audit.chain import Entry
    from src.storage.minio_service import MinioStorageService

STEP_SECONDS = 4.0  # A page waits for this. The rest is checked when it asks the next time.
_AGAIN_AFTER_SECONDS = 24 * 3600.0
_MOST_PROBLEMS = 20


@dataclass(frozen=True)
class _Checked:
    """What is remembered of a part."""

    etag: str
    at: float
    first: int = 0
    last: int = 0
    previous: str | None = None
    hashes: dict[int, str] = field(default_factory=dict)  # of all entries in the newest part, else of the last one
    events: int = 0
    old_events: int = 0
    missing: int = 0
    newest_at: str | None = None
    problems: tuple[str, ...] = ()


@dataclass(frozen=True)
class Result:
    """What is known about the history.

    status: valid, invalid, incomplete (nothing was changed, but events are known to be missing), checking (nothing was
    found yet, and not everything is checked) or no_events
    """

    status: str
    problems: list[str]
    events: int
    old_events: int
    missing_events: int
    waiting: int  # objects that are not checked yet
    newest_at: str | None
    newest_sequence: int | None = None  # to note elsewhere: with it a history that was written anew can be told
    newest_hash: str | None = None


class LogCheck:
    """Knows what of the log was checked. Keep one for as long as the program runs."""

    def __init__(self, storage: MinioStorageService, clock: Callable[[], float] = time.monotonic) -> None:
        self._storage = storage
        self._clock = clock
        self._parts: dict[str, _Checked] = {}
        self._seen: list[str] = []  # what does not fit to an earlier look; it stays true when everything fits again
        self._guard: OneAtATime[Result] = OneAtATime()

    def run(self) -> Result:
        """Check what is new, for a few seconds at most. Return the last result while another check runs.

        Raises whatever the storage raises when it does not answer.
        """
        return self._guard.run(self._run)

    def _run(self) -> Result:
        problems: list[str] = []
        try:
            head, _ = read_head(self._storage)  # before the list: the log may grow meanwhile, but not shrink
            has_head = head is not None
        except DamagedError as error:
            head, has_head = None, True
            problems.append(str(error))
        listed = list_parts(self._storage)
        waiting = self._read(listed)
        if (listed and not has_head) or (not listed and head is not None and head.sequence > 0):
            problems.append("The record of the newest entry is missing" if listed else "All entries are missing")
        problems += self._chain(listed, head)
        result = self._sum_up(problems, waiting, is_empty=not listed)
        return replace(result, newest_sequence=head.sequence, newest_hash=head.hash) if head else result

    def _read(self, listed: dict[str, str]) -> int:
        """Read what is new or changed, then what was checked long ago. Return how much of the first is left."""
        for key in self._parts.keys() - listed.keys():
            self._remember(f"The object {key} was there before and is missing now")
            del self._parts[key]
        until = self._clock() + STEP_SECONDS
        unknown = [key for key, etag in listed.items() if key not in self._parts or self._parts[key].etag != etag]
        long_ago = self._clock() - _AGAIN_AFTER_SECONDS
        old = [key for key, part in self._parts.items() if part.at < long_ago and key not in unknown]
        waiting = len(unknown)
        for key in [*unknown, *old]:
            self._parts[key] = self._check(key, self._parts.get(key))
            waiting = max(0, waiting - 1)
            if self._clock() >= until:  # after the first one, so that every request gets further
                break
        for key in list(listed)[:-1]:  # only the newest part can still grow, and the head names an entry in it
            part = self._parts.get(key)
            if part and len(part.hashes) > 1:
                self._parts[key] = replace(part, hashes={part.last: part.hashes[part.last]})
        return waiting

    def _check(self, key: str, before: _Checked | None) -> _Checked:
        try:
            stored = read_part(self._storage, key)
        except (DamagedError, FileNotFoundError) as error:
            text = str(error) if isinstance(error, DamagedError) else f"The object {key} is missing"
            return _Checked("", self._clock(), problems=(text,))
        checked = _check_entries(stored.entries, stored.etag, self._clock())
        # A part only grows. What was its last entry must still be there.
        if before and before.last and checked.hashes.get(before.last) != before.hashes.get(before.last):
            self._remember(f"Entries up to {before.last} are not the ones that were there before")
        return checked

    def _remember(self, problem: str) -> None:
        if problem not in self._seen:
            self._seen.append(problem)

    def _chain(self, listed: dict[str, str], head: Head | None) -> list[str]:
        """Say where the parts do not fit together. Next to one that is not checked yet, nothing can be said."""
        problems = []
        before: _Checked | None = _Checked("", 0.0, hashes={})
        for key in listed:
            part = self._parts.get(key)
            if part is not None and part.first and before is not None:
                if part.first > before.last + 1:
                    problems.append(_missing(before.last + 1, part.first - 1))
                elif part.first <= before.last or part.previous != before.hashes.get(before.last):
                    problems.append(f"Entry {part.first} does not follow the one before it")
            before = part if part is not None and part.first else None
        if head is None or before is None or not listed:
            return problems
        if head.sequence > before.last:
            problems.append(_missing(before.last + 1, head.sequence, are_newest=True))
        elif head.sequence >= before.first and before.hashes.get(head.sequence) != head.hash:
            problems.append(f"Entry {head.sequence} is not the one that was recorded as the newest")
        elif head.sequence < before.first - 1 or (head.sequence == before.first - 1 and head.hash != before.previous):
            problems.append("The record of the newest entry does not fit to the entries")
        return problems

    def _sum_up(self, problems: list[str], waiting: int, *, is_empty: bool) -> Result:
        parts = [self._parts[key] for key in sorted(self._parts)]
        problems = [*self._seen, *problems, *(problem for part in parts for problem in part.problems)]
        missing = sum(part.missing for part in parts)
        if problems:
            status = "invalid"
        elif is_empty:
            status = "no_events"
        elif waiting:
            status = "checking"
        else:
            status = "incomplete" if missing else "valid"
        if len(problems) > _MOST_PROBLEMS:
            problems = [*problems[:_MOST_PROBLEMS], f"And {len(problems) - _MOST_PROBLEMS} more"]
        return Result(
            status=status,
            problems=problems,
            events=sum(part.events for part in parts),
            old_events=sum(part.old_events for part in parts),
            missing_events=missing,
            waiting=waiting,
            newest_at=next((part.newest_at for part in reversed(parts) if part.newest_at), None),
        )


def _missing(first: int, last: int, *, are_newest: bool = False) -> str:
    if first == last:
        return f"The newest one, entry {first}, is missing" if are_newest else f"Entry {first} is missing"
    return (
        f"The newest ones, entries {first} to {last}, are missing"
        if are_newest
        else f"Entries {first} to {last} are missing"
    )


def _check_entries(entries: tuple[Entry, ...], etag: str, at: float) -> _Checked:
    problems = []
    events = old_events = 0
    newest_at = None
    before = None
    for entry in entries:
        if not entry.is_unchanged:
            problems.append(f"Entry {entry.sequence} was changed")
        if before and (entry.sequence, entry.previous) != (before.sequence + 1, before.hash):
            problems.append(f"Entry {entry.sequence} does not follow the one before it")
        if entry.kind == Kind.EVENT:
            event, problem = problem_of_event(entry.content)
            if problem and entry.is_unchanged:  # otherwise the cause is named already
                problems.append(f"Entry {entry.sequence} {problem}")
            events += 1
            old_events += bool(event) and is_old(event)
            newest_at = str(event.get("timestamp")) if event.get("timestamp") else newest_at
        elif entry.kind == Kind.DAMAGED:
            problems.append(f"Entry {entry.sequence}: {entry.content}")
        before = entry
    return _Checked(
        etag=etag,
        at=at,
        first=entries[0].sequence,
        last=entries[-1].sequence,
        previous=entries[0].previous,
        hashes={entry.sequence: entry.hash for entry in entries},
        events=events,
        old_events=old_events,
        missing=sum(
            entry.missing for entry in entries if entry.kind == Kind.MISSING and isinstance(entry.missing, int)
        ),
        newest_at=newest_at,
        problems=tuple(problems),
    )
