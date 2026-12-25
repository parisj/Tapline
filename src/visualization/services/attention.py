"""What needs somebody, out of what every folder did and what was measured there.

With many folders nobody can look at each one, so this decides what is worth showing, and joins what has one cause:
eight folders that stop together are one entry and not eight.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence

CLEAN_STEPS = 5  # as many steps with files and without a failure end a series of failures
KNOWN_STEPS = 5  # less is not enough to say what is usual for a folder
SHORTEST_SILENCE = 600  # seconds
SILENCE = 2  # times the longest pause a folder has made more than once
TOGETHER = 600  # seconds between the first and the last folder of one cause
FEW = 3  # folders that make a cause of their own likely
MOST = 0.75  # of all folders, so that a group that stops is not taken for the facility
HALF = 0.5  # of a group, or of the folders with the same processor
KIN = 2  # folders of one group with the same processor: what begins together there is one cause


class Kind(StrEnum):
    """What is wrong. The order is that of the list: the first ones concern most."""

    UNREACHABLE = "unreachable"
    SILENT = "silent"
    FAILING = "failing"
    DRIFTING = "drifting"


@dataclass(frozen=True)
class Source:
    """A watched folder: where it belongs to, and which device it is on."""

    key: str
    processor: str | None = None
    group: str | None = None
    client: str | None = None


@dataclass(frozen=True)
class Course:
    """How many files a folder finished in every step of the same length. None where nothing was recorded."""

    completed: Sequence[int | None]
    failed: Sequence[int | None]


@dataclass(frozen=True)
class Trouble:
    """What is wrong with some folders, since when, and how many of their files failed since."""

    kind: Kind
    folders: tuple[str, ...]
    since: float
    failed: int = 0
    files: int = 0
    scope: str = "folder"  # what they have in common: all, group, processor, kin, client or folder
    name: str | None = None  # of the group, the processor or the client
    metric: str | None = None  # which one left its usual range


@dataclass(frozen=True)
class Episode:
    """A time in which something was wrong with a folder. until: None while it lasts."""

    kind: Kind
    since: float
    until: float | None
    failed: int = 0
    files: int = 0


Counts = list[tuple[int, int] | None]  # files and failed ones per step, None where nothing was recorded


def episodes(course: Course, times: Sequence[float], step: float) -> list[Episode]:
    """Say what was wrong with a folder, and when. ``times`` are the ends of the steps."""
    counts: Counts = [
        None if done is None or failed is None else (done + failed, failed)
        for done, failed in zip(course.completed, course.failed, strict=True)
    ]
    busy = [i for i, count in enumerate(counts) if count and count[0] > 0]
    if not busy:
        return []  # Nothing came for as long as anybody looks. That may be how it is meant to be.
    silent = _silent(busy, counts, times, step)
    is_silent = any(episode.until is None for episode in silent)
    return sorted([*_failing(busy, counts, times, step, is_over=is_silent), *silent], key=lambda one: one.since)


def trouble_of(key: str, course: Course, times: Sequence[float], step: float) -> Trouble | None:
    """Say what is wrong with a folder now."""
    last = [episode for episode in episodes(course, times, step) if episode.until is None]
    return Trouble(last[-1].kind, (key,), last[-1].since, last[-1].failed, last[-1].files) if last else None


def _failing(
    busy: Sequence[int], counts: Counts, times: Sequence[float], step: float, *, is_over: bool
) -> list[Episode]:
    """Join failures until enough steps in a row had none."""
    runs: list[list[int]] = []  # places in ``busy`` of the steps with failures
    for place, i in enumerate(busy):
        if not (counts[i] or (0, 0))[1]:
            continue
        if runs and place - runs[-1][-1] <= CLEAN_STEPS:
            runs[-1].append(place)
        else:
            runs.append([place])
    found = []
    for run in runs:
        lasts = not is_over and len(busy) - 1 - run[-1] < CLEAN_STEPS
        first, last = busy[run[0]], busy[-1] if lasts else busy[run[-1]]
        own = [count for count in counts[first : last + 1] if count]
        until = None if lasts else times[last]
        failed = sum(failed for _, failed in own)
        found.append(Episode(Kind.FAILING, times[first] - step, until, failed, sum(files for files, _ in own)))
    return found


def _silent(busy: Sequence[int], counts: Counts, times: Sequence[float], step: float) -> list[Episode]:
    """Find the pauses that were longer than usual for the folder."""
    if len(busy) < KNOWN_STEPS:
        return []
    # The first pause may have begun before the first step, so it is at least this long.
    pauses = sorted([busy[0], *(after - before - 1 for before, after in pairwise(busy))])
    usual = pauses[-2]  # What happened once may have been an outage. What happens twice is how the folder works.
    found = []
    for before, after in pairwise([*busy, len(counts)]):
        # When nobody reports, nobody knows whether files came. Only what is known in one piece counts, so a restart of
        # the pipeline during an outage does not hide the outage.
        unknown = [i for i in range(before, after) if counts[i] is None]
        begin = unknown[-1] if unknown else before
        pause = after - begin - 1
        if pause * step >= SHORTEST_SILENCE and pause > SILENCE * usual:
            until = times[after] - step if after < len(counts) else None
            found.append(Episode(Kind.SILENT, times[before], until))
    return found


def joined(troubles: Iterable[Trouble], folders: Sequence[Source]) -> list[Trouble]:
    """Make one entry of what has one cause, and put the entries into the order somebody should look at them."""
    left = list(troubles)
    by_key = {folder.key: folder for folder in folders}
    scopes: list[tuple[str, int, float, Callable[[Source], str | None]]] = [
        ("all", FEW, MOST, lambda _: ""),
        ("group", FEW, HALF, lambda source: source.group),
        ("processor", FEW, HALF, lambda source: source.processor),
        ("kin", KIN, 0, lambda source: f"{source.group}/{source.processor}" if source.group else None),
    ]
    found: list[Trouble] = []
    for scope, fewest, share, of in scopes:
        members = _by(folders, of)
        for name, together in _together(left, lambda trouble, of=of: of(by_key[trouble.folders[0]])):  # type: ignore[misc]
            if len(together) < max(fewest, math.ceil(len(members[name]) * share)):
                continue
            found.append(_as_one(together, scope, name or None))
            left = [trouble for trouble in left if trouble not in together]
    return sorted([*found, *left], key=_urgency)


def _together(troubles: Sequence[Trouble], of: Callable[[Trouble], str | None]) -> Iterable[tuple[str, list[Trouble]]]:
    """Find what began at about the same time and has something in common."""
    alike: dict[tuple[Hashable, Hashable, str], list[Trouble]] = defaultdict(list)
    for trouble in troubles:
        name = of(trouble)
        if name is not None:
            alike[trouble.kind, trouble.metric, name].append(trouble)
    for (*_, name), some in alike.items():
        some.sort(key=lambda trouble: trouble.since)
        begin = 0
        while begin < len(some):
            end = begin
            while end < len(some) and some[end].since - some[begin].since <= TOGETHER:
                end += 1
            yield name, some[begin:end]
            begin = end


def _by(folders: Sequence[Source], of: Callable[[Source], str | None]) -> Mapping[str, list[Source]]:
    found: dict[str, list[Source]] = defaultdict(list)
    for folder in folders:
        name = of(folder)
        if name is not None:
            found[name].append(folder)
    return found


def _as_one(troubles: Sequence[Trouble], scope: str, name: str | None) -> Trouble:
    return Trouble(
        troubles[0].kind,
        tuple(key for trouble in troubles for key in trouble.folders),
        min(trouble.since for trouble in troubles),
        failed=sum(trouble.failed for trouble in troubles),
        files=sum(trouble.files for trouble in troubles),
        scope=scope,
        name=name,
        metric=troubles[0].metric,
    )


def _urgency(trouble: Trouble) -> tuple[bool, int, int, float]:
    """What concerns many folders comes first, then what loses files, then what has lasted longest."""
    is_one = len(trouble.folders) < FEW
    order = [Kind.UNREACHABLE, Kind.FAILING, Kind.SILENT, Kind.DRIFTING].index(trouble.kind)
    return is_one, order, -trouble.failed, trouble.since
