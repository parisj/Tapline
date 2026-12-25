"""What there is to say about a cause: what it was before, how the other places do, and how much it has cost.

Everything is computed from what was measured and counted. What cannot be known is None, and the page shows a dash.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from src.visualization.services.pipeline_stats import FolderCourses
    from src.visualization.services.signal_store import Numbers

MOST_LINES = 12  # more curves than this are shown as the band most of them are in
_FEWEST_TO_CUT = 40  # places; below that the lowest and the highest one are named
_NEAR = 8  # a value has arrived when it is within this part of the usual width
_STEPS_BEFORE = 5  # with files, to say how often they usually come


def plain(values: Numbers) -> list[float | None]:
    """Return numbers for the page: six digits are more than anybody sees, and half of what would be sent."""
    return [None if np.isnan(value) else short(float(value)) for value in values]


def short(value: float | None) -> float | None:
    """Return a number with at most six digits."""
    return None if value is None else float(f"{value:.6g}")


def others(curves: Numbers, now: Sequence[float]) -> dict[str, Any]:
    """Describe the places that measure the same and are as usual, one row for each."""
    known = sorted(value for value in now if not np.isnan(value))
    cut = (0.05, 0.95) if len(known) >= _FEWEST_TO_CUT else (0.0, 1.0)
    span = [short(known[round((len(known) - 1) * share)]) for share in cut] if known else None
    is_few = len(curves) <= MOST_LINES
    return {
        "count": len(curves),
        "now": span,
        "lines": [plain(curve) for curve in curves] if is_few else [],
        "low": [] if is_few else plain(_across(curves, 10)),
        "high": [] if is_few else plain(_across(curves, 90)),
        "middle": plain(_across(curves, 50)),
    }


def _across(curves: Numbers, percent: float) -> Numbers:
    """Return a percentile of every step over all places, NaN where none was measured."""
    found = np.full(curves.shape[1] if len(curves) else 0, np.nan)
    for step in range(len(found)):
        known = curves[:, step][~np.isnan(curves[:, step])]
        if len(known):
            found[step] = np.percentile(known, percent)
    return found


def change(curve: Numbers, times: Sequence[float], since: float, usual: Sequence[float]) -> dict[str, Any]:
    """Say what a value was before it left its range, and how long it took to get to where it is."""
    ends = np.array(times, float)
    before = curve[(ends <= since) & ~np.isnan(curve)]
    after = np.flatnonzero((ends > since) & ~np.isnan(curve))
    took = None
    if len(after):
        near = (usual[1] - usual[0]) / _NEAR
        arrived = next(i for i in after if abs(curve[i] - curve[after[-1]]) <= near)
        took = float(ends[arrived] - since)
    return {"before": short(float(np.median(before))) if len(before) else None, "took": took}


def failures(recent: FolderCourses | None, folders: Sequence[str], since: float) -> dict[str, Any]:
    """Count the failed files of some places in steps of six minutes, and how many failed before it began."""
    if recent is None:
        return {"times": [], "counts": [], "failed_before": None}
    rows = [recent.failed[key] for key in folders if key in recent.failed]
    together = [
        None if any(row[i] is None for row in rows) else sum(row[i] or 0 for row in rows)
        for i in range(len(recent.times))
    ]
    width = 3
    first = len(together) % width
    times, counts = [], []
    for begin in range(first, len(together), width):
        part = [count for count in together[begin : begin + width] if count is not None]
        times.append(recent.times[begin + width - 1])
        counts.append(sum(part) if part else None)
    earlier = [count for count, time in zip(together, recent.times, strict=True) if time <= since]
    known = [count for count in earlier if count is not None]
    return {"times": times, "counts": counts, "failed_before": sum(known) if known else None}


def rhythm(recent: FolderCourses | None, folders: Sequence[str], since: float, at: float) -> dict[str, Any]:
    """Say how often a file came to a place before it fell silent, and how many are missing by now."""
    gaps = []
    for key in folders if recent else ():
        rows = [side[key] for side in (recent.completed, recent.failed) if key in side]  # type: ignore[union-attr]
        steps = [
            sum(row[i] or 0 for row in rows)
            for i, time in enumerate(recent.times)  # type: ignore[union-attr]
            if time <= since and all(row[i] is not None for row in rows)
        ]
        length = recent.times[1] - recent.times[0]  # type: ignore[union-attr]
        if rows and sum(steps) and sum(1 for count in steps if count) >= _STEPS_BEFORE:
            gaps.append(length * len(steps) / sum(steps))
    if not gaps:
        return {"every": None, "missing": None}
    return {"every": round(float(np.median(gaps)), 1), "missing": round(sum((at - since) / gap for gap in gaps))}


def elsewhere(wrong: Sequence[str], groups: Mapping[str, str | None]) -> dict[str, Any] | None:
    """Return how many places of another group have the same trouble. ``groups``: of every place with the processor."""
    own = {groups[key] for key in wrong}
    others = Counter(group for group in groups.values() if group and group not in own)
    if len(own) != 1 or not others:
        return None
    group, count = max(others.items(), key=lambda item: (item[1], item[0]))
    return {"group": group, "wrong": 0, "of": count}


def pace(recent: FolderCourses | None) -> dict[str, float | None]:
    """Compare the last half hour with the hours before, in files per minute."""
    nothing: dict[str, float | None] = {"now": None, "before": None, "failed_now": None, "failed_before": None}
    if recent is None:
        return nothing
    up = np.array(recent.was_up)
    step = (recent.times[1] - recent.times[0]) / 60
    last = max(1, round(30 / step))

    def rates(*sides: Mapping[str, Sequence[int | None]]) -> tuple[float | None, float | None]:
        rows = [[count or 0 for count in row] for side in sides for row in side.values()]
        total = np.sum(rows, axis=0) if rows else np.zeros(len(up))
        parts = (total[-last:][up[-last:]], total[:-last][up[:-last]])
        now, before = (short(float(part.mean() / step)) if len(part) else None for part in parts)
        return now, before

    now, before = rates(recent.completed, recent.failed)
    failed_now, failed_before = rates(recent.failed)
    return {"now": now, "before": before, "failed_now": failed_now, "failed_before": failed_before}
