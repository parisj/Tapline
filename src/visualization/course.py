"""The course of a metric over time, in steps few enough to be drawn."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

MOST_STEPS = 60


def course(windows: Sequence[dict[str, Any]], most: int = MOST_STEPS) -> list[dict[str, Any]]:
    """Join the windows of a metric into at most ``most`` steps of equal length.

    A window has ``start`` and ``end`` in seconds, and ``sum``, ``numbers`` (how many), ``min`` and ``max`` of its
    values. A step has the ``time`` of its end, and ``avg``, ``min`` and ``max``, which are None where nothing was
    recorded, so that a pause stays visible.
    """
    needed = ("start", "end", "sum", "min", "max")
    known = [window for window in windows if window["numbers"] and None not in map(window.get, needed)]
    if not known:
        return []
    first = min(window["start"] for window in known)
    last = max(window["end"] for window in known)
    shortest = max(1, min(window["end"] - window["start"] for window in known))
    length = shortest * max(1, math.ceil((last - first) / (shortest * most)))
    steps: dict[int, list[dict[str, Any]]] = {}
    for window in known:
        steps.setdefault(int((window["start"] - first) // length), []).append(window)
    return [_step(first + (i + 1) * length, steps.get(i, [])) for i in range(max(steps) + 1)]


def _step(time: float, windows: list[dict[str, Any]]) -> dict[str, Any]:
    if not windows:
        return {"time": time, "avg": None, "min": None, "max": None}
    return {
        "time": time,
        "avg": sum(window["sum"] for window in windows) / sum(window["numbers"] for window in windows),
        "min": min(window["min"] for window in windows),
        "max": max(window["max"] for window in windows),
    }
