"""What was measured in every folder over the last day, minute by minute, small enough to stay in memory.

A window of the aggregation is read once. Of its values only their sum and number are kept for each folder: 24 hours of
one metric in one folder take 29 KB. A yes counts as 1, so the mean of yes and no is a share. For names the share of the
most frequent one is kept.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

MINUTES = 1440
_MOST_NAMES = 12  # of one metric; the rarest one makes room for a new one

Numbers = np.ndarray[Any, np.dtype[np.float64]]


@dataclass
class _Day:
    """Sum and number of the values of every minute. A minute is overwritten a day later."""

    minute: np.ndarray[Any, np.dtype[np.int64]] = field(default_factory=lambda: np.full(MINUTES, -1, np.int64))
    total: Numbers = field(default_factory=lambda: np.zeros(MINUTES))
    count: Numbers = field(default_factory=lambda: np.zeros(MINUTES))

    def amount(self, since: int) -> float:
        """Return how many values there were after a minute."""
        return float(self.count[self.minute > since].sum())

    def add(self, minute: int, total: float, count: float) -> None:
        at = minute % MINUTES
        if self.minute[at] > minute:
            return  # older than a day
        if self.minute[at] != minute:
            self.minute[at], self.total[at], self.count[at] = minute, 0.0, 0.0
        self.total[at] += total
        self.count[at] += count


class SignalCourse:
    """One metric of one processor in all folders."""

    def __init__(self) -> None:
        self._numbers: dict[str, _Day] = {}
        self._names: dict[str, dict[str, _Day]] = {}  # by folder and name
        self._all_names: dict[str, _Day] = {}  # by folder: how many values of any name
        self._tally: dict[str, _Day] = {}  # by name, in all folders together
        self._read: dict[str, float] = {}  # the documents that were added, with the end of their windows
        self.unit: str | None = None

    @property
    def known(self) -> Mapping[str, float]:
        """The keys of the documents that are in here."""
        return self._read

    @property
    def leading(self) -> str | None:
        """The most frequent name, or None when numbers are measured."""
        if self._numbers or not self._tally:
            return None
        newest = max(int(day.minute.max()) for day in self._tally.values())
        return max(self._tally, key=lambda name: self._tally[name].amount(newest - MINUTES))

    @property
    def folders(self) -> list[str]:
        """Every folder something is known of."""
        return sorted(self._numbers or self._names)

    def add(self, documents: Iterable[tuple[str, Mapping[str, Any]]]) -> None:
        """Add windows that are not in here yet, given with their keys."""
        for key, document in documents:
            start, end = document.get("window_start_unix"), document.get("window_end_unix")
            self._read[key] = float(end or 0)
            if start is None:
                continue
            unit = (document.get("meta") or {}).get("unit")
            self.unit = str(unit)[:12] if unit else self.unit
            for folder, sums in (document.get("folders") or {}).items():
                self._add(folder, int(start) // 60, sums)

    def _add(self, folder: str, minute: int, sums: Mapping[str, Any]) -> None:
        if sums.get("numeric_count"):
            self._numbers.setdefault(folder, _Day()).add(minute, sums["sum"], sums["numeric_count"])
        tally = sums.get("tally")
        if not tally:
            return
        self._all_names.setdefault(folder, _Day()).add(minute, 0, sum(tally.values()))
        for name, count in tally.items():
            if name not in self._tally and len(self._tally) >= _MOST_NAMES:
                self._drop_rarest(minute)
            self._tally.setdefault(name, _Day()).add(minute, count, count)
            self._names.setdefault(folder, {}).setdefault(name, _Day()).add(minute, count, count)

    def _drop_rarest(self, now: int) -> None:
        """Make room for a name. The one that was seen least in the day before goes."""
        rarest = min(self._tally, key=lambda name: self._tally[name].amount(now - MINUTES))
        del self._tally[rarest]
        for names in self._names.values():
            names.pop(rarest, None)

    def forget(self, before: float) -> None:
        """Forget the keys of windows nobody will ask for again."""
        self._read = {key: end for key, end in self._read.items() if end >= before}

    def steps(self, folders: Sequence[str], end: int, step: int, count: int) -> tuple[Numbers, Numbers]:
        """Return sum and number of the values in ``count`` steps of ``step`` minutes before the minute ``end``.

        One row for each folder, one column for each step.
        """
        first = end - step * count
        totals, counts = np.zeros((len(folders), count)), np.zeros((len(folders), count))

        def fill(row: Numbers, day: _Day | None, what: str) -> None:
            if day is not None:
                wanted = (day.minute >= first) & (day.minute < end)
                row[:] = np.bincount((day.minute[wanted] - first) // step, getattr(day, what)[wanted], count)

        name = self.leading
        for row, folder in enumerate(folders):
            sums = self._numbers.get(folder) if name is None else self._names.get(folder, {}).get(name)
            fill(totals[row], sums, "total")
            fill(counts[row], sums if name is None else self._all_names.get(folder), "count")
        return totals, counts


def means(totals: Numbers, counts: Numbers) -> Numbers:
    """Return the mean of every step, NaN where nothing was measured."""
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.asarray(np.where(counts > 0, totals / counts, np.nan))


STEP = 10  # minutes; what is usual is said about steps of this length
KNOWN_STEPS = 12  # two hours; less is not enough to say what is usual
FAR = 3.5  # times the usual distance from the middle, a common limit for the modified z-score
OUTSIDE_STEPS = 3  # one after the other, so that a single odd file is not a problem
_NORMAL = 1.4826  # makes the median distance comparable with a standard deviation
_LEAST_SHARE = 0.02  # of the middle: where all values agree, a tiny difference is none


def usual(steps: Numbers) -> Numbers:
    """Return the usual range of every row, as lowest and highest value. NaN where too little is known.

    The middle and the distance from it are medians, so half a day of odd values does not make them usual.
    """
    found = np.full((len(steps), 2), np.nan)
    for row, values in enumerate(steps):
        known = values[~np.isnan(values)]
        if len(known) < KNOWN_STEPS:
            continue
        middle = float(np.median(known))
        far = max(FAR * _NORMAL * float(np.median(np.abs(known - middle))), abs(middle) * _LEAST_SHARE)
        low = middle - far if known.min() < 0 else max(0.0, middle - far)  # A count is never below nothing.
        found[row] = low, middle + far
    return found


def usual_share(totals: Numbers, counts: Numbers) -> Numbers:
    """Return the usual range of shares.

    Of a few files a share jumps by chance, and of many it moves with what is measured. The range is as wide as the
    larger of the two.
    """
    found = np.full((len(totals), 2), np.nan)
    for row, (total, count) in enumerate(zip(totals, counts, strict=True)):
        if np.count_nonzero(count) < KNOWN_STEPS:
            continue
        share = float(total.sum() / count.sum())
        far = FAR * float(np.sqrt(share * (1 - share) / np.median(count[count > 0])))
        steps = total[count > 0] / count[count > 0]
        middle = float(np.median(steps))
        moves = FAR * _NORMAL * float(np.median(np.abs(steps - middle)))
        far = max(far, moves, _LEAST_SHARE)
        found[row] = max(0.0, share - far), min(1.0, share + far)
    return found


def outside_since(values: Numbers, low: float, high: float) -> int | None:
    """Return the step from which on every known value is outside of the usual range, or None."""
    if np.isnan(low):
        return None
    known = np.flatnonzero(~np.isnan(values))
    is_out = (values[known] < low) | (values[known] > high)
    length = len(is_out) if is_out.all() else int(np.argmin(is_out[::-1]))
    return int(known[-length]) if length >= OUTSIDE_STEPS else None


def outside_from(course: SignalCourse, folder: str, until: int, low: float, high: float) -> int | None:
    """Return the minute since 1970 from which on a value is outside of its usual range, or None.

    Its steps begin at full ten minutes and not at the moment somebody looks, so that later the answer is the same.
    """
    end = until // STEP * STEP
    count = MINUTES // STEP
    begin = outside_since(means(*course.steps([folder], end, STEP, count))[0], low, high)
    if begin is None:
        return None
    first = end - STEP * (count - begin)
    # Where in that step, or in the one before it, was the last value that is as usual?
    values = means(*course.steps([folder], first + STEP, 1, 2 * STEP))[0]
    usual_ones = np.flatnonzero((values >= low) & (values <= high))
    after = np.flatnonzero(~np.isnan(values))
    if len(usual_ones):
        after = after[after > usual_ones[-1]]
    return first - STEP + int(after[0]) if len(after) else first
