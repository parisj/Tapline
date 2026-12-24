"""What needs somebody, out of what every station did.

A station is a watched folder. With many of them nobody can look at each one, so this decides what is worth a line, and
joins what has one cause: eight stations of a line that stop together are one entry and not eight.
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
KNOWN_STEPS = 5  # less is not enough to say what is usual for a station
SHORTEST_SILENCE = 600  # seconds
SILENCE = 2  # times the longest pause a station has made more than once
TOGETHER = 600  # seconds between the first and the last station of one cause
FEW = 3  # stations that make a cause of their own likely
MOST = 0.75  # of all stations, so that a line that stops is not taken for the facility
HALF = 0.5  # of a line, or of the stations with the same processor


class Kind(StrEnum):
    """What is wrong. The order is that of the list: the first ones concern most."""

    UNREACHABLE = "unreachable"
    SILENT = "silent"
    FAILING = "failing"


@dataclass(frozen=True)
class Station:
    """A watched folder: where it belongs to, and which device it is on."""

    key: str
    processor: str | None = None
    group: str | None = None
    client: str | None = None


@dataclass(frozen=True)
class Course:
    """How many files a station finished in every step of the same length. None where nothing was recorded."""

    completed: Sequence[int | None]
    failed: Sequence[int | None]


@dataclass(frozen=True)
class Trouble:
    """What is wrong with some stations, since when, and how many of their files failed since."""

    kind: Kind
    stations: tuple[str, ...]
    since: float
    failed: int = 0
    files: int = 0
    scope: str = "station"  # what they have in common: all, group, processor, client or station
    name: str | None = None  # of the group, the processor or the client


def trouble_of(key: str, course: Course, times: Sequence[float], step: float) -> Trouble | None:
    """Say what is wrong with a station now. ``times`` are the ends of the steps."""
    counts = [
        None if done is None or failed is None else (done + failed, failed)
        for done, failed in zip(course.completed, course.failed, strict=True)
    ]
    busy = [i for i, count in enumerate(counts) if count and count[0] > 0]
    if not busy:
        return None  # Nothing came for as long as anybody looks. That may be how it is meant to be.
    silence = _silence(busy, counts, times, step)
    if silence is not None:
        return Trouble(Kind.SILENT, (key,), silence)
    clean = 0
    first = None
    for i in reversed(busy):
        if (counts[i] or (0, 0))[1]:
            first, clean = i, 0
        else:
            clean += 1
        if clean == CLEAN_STEPS:
            break
    if first is None:
        return None
    since = [count for count in counts[first:] if count]
    return Trouble(
        Kind.FAILING,
        (key,),
        times[first] - step,
        failed=sum(failed for _, failed in since),
        files=sum(files for files, _ in since),
    )


def _silence(busy: list[int], counts: Sequence[object], times: Sequence[float], step: float) -> float | None:
    """Return since when a station is quiet, if that is longer than usual for it."""
    if len(busy) < KNOWN_STEPS or counts[-1] is None:  # When nobody reports, nobody knows whether files came.
        return None
    # The first pause may have begun before the first step, so it is at least this long.
    pauses = sorted([busy[0], *(after - before - 1 for before, after in pairwise(busy))])
    usual = pauses[-2]  # What happened once may have been an outage. What happens twice is how the station works.
    now = len(counts) - 1 - busy[-1]
    is_long = now * step >= SHORTEST_SILENCE and now > SILENCE * usual
    return times[busy[-1]] if is_long else None


def joined(troubles: Iterable[Trouble], stations: Sequence[Station]) -> list[Trouble]:
    """Make one entry of what has one cause, and put the entries into the order somebody should look at them."""
    left = list(troubles)
    by_key = {station.key: station for station in stations}
    scopes: list[tuple[str, float, Callable[[Station], str | None]]] = [
        ("all", MOST, lambda _: ""),
        ("group", HALF, lambda station: station.group),
        ("processor", HALF, lambda station: station.processor),
    ]
    found: list[Trouble] = []
    for scope, share, of in scopes:
        members = _by(stations, of)
        for name, together in _together(left, lambda trouble, of=of: of(by_key[trouble.stations[0]])):  # type: ignore[misc]
            if len(together) < max(FEW, math.ceil(len(members[name]) * share)):
                continue
            found.append(_as_one(together, scope, name or None))
            left = [trouble for trouble in left if trouble not in together]
    return sorted([*found, *left], key=_urgency)


def _together(troubles: Sequence[Trouble], of: Callable[[Trouble], str | None]) -> Iterable[tuple[str, list[Trouble]]]:
    """Find what began at about the same time and has something in common."""
    alike: dict[tuple[Hashable, str], list[Trouble]] = defaultdict(list)
    for trouble in troubles:
        name = of(trouble)
        if name is not None:
            alike[trouble.kind, name].append(trouble)
    for (_, name), some in alike.items():
        some.sort(key=lambda trouble: trouble.since)
        begin = 0
        while begin < len(some):
            end = begin
            while end < len(some) and some[end].since - some[begin].since <= TOGETHER:
                end += 1
            yield name, some[begin:end]
            begin = end


def _by(stations: Sequence[Station], of: Callable[[Station], str | None]) -> Mapping[str, list[Station]]:
    found: dict[str, list[Station]] = defaultdict(list)
    for station in stations:
        name = of(station)
        if name is not None:
            found[name].append(station)
    return found


def _as_one(troubles: Sequence[Trouble], scope: str, name: str | None) -> Trouble:
    return Trouble(
        troubles[0].kind,
        tuple(key for trouble in troubles for key in trouble.stations),
        min(trouble.since for trouble in troubles),
        failed=sum(trouble.failed for trouble in troubles),
        files=sum(trouble.files for trouble in troubles),
        scope=scope,
        name=name,
    )


def _urgency(trouble: Trouble) -> tuple[bool, int, int, float]:
    """What concerns many stations comes first, then what loses files, then what has lasted longest."""
    is_one = len(trouble.stations) < FEW
    order = [Kind.UNREACHABLE, Kind.FAILING, Kind.SILENT].index(trouble.kind)
    return is_one, order, -trouble.failed, trouble.since
