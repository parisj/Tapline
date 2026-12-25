"""Explains what is wrong: since when, what it was before, what it cost, and how the places do where all is well."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np

from src.visualization.services.attention import Kind, Trouble
from src.visualization.services.evidence import (
    CHANGE_STEP,
    change,
    elsewhere,
    failures,
    others,
    plain,
    rhythm,
    worked_since,
)
from src.visualization.services.signal_state import Now, Period, Signal, latest_of, place_of
from src.visualization.services.signal_store import STEP, Numbers, means

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from src.visualization.services.pipeline_stats import FolderCourses

_LAST_HOUR = 60 // STEP  # steps
_STEPS_BEFORE = 36  # three hours, to say what a value was before
_SAME = 240  # seconds; a counter and the history mean the same file when they are not further apart


def explained(
    trouble: Trouble,
    now: Now,
    period: Period,
    failed: Sequence[dict[str, Any]],
    newest: Mapping[str, dict[str, Any]],
) -> dict[str, Any]:
    """Add what there is to see: the newest file that failed and why, or the course until it stopped."""
    by_key = {folder.key: folder for folder in now.folders}
    processors = {by_key[key].processor for key in trouble.folders}
    processor = by_key[trouble.folders[0]].processor
    first = trouble.folders[0]
    signal = now.of(first, trouble.metric) if trouble.metric else now.leading(first)
    own = [file for file in failed if trouble.kind == Kind.FAILING and file["folder"] in trouble.folders]
    reasons = Counter(file["error"] for file in own if file["error"])
    same = [key for key in trouble.folders if signal is None or key in signal.folders]
    last = max((newest[key] for key in same if key in newest), key=lambda file: str(file["at"]), default=None)
    start = began(trouble, trouble.folders, newest)
    return {
        **asdict(trouble),
        "since": start,
        "processor": processor if len(processors) == 1 else None,
        "metric": signal.metric.metric_name if signal else None,
        "signals": [name_of(one) for one in _concerned(trouble, now)],
        "reason": reasons.most_common(1)[0][0] if reasons else None,
        "file": own[0] if own else last,
        **_compared(trouble, signal, same, now, period),
        **_counted(trouble, now, start),
    }


def name_of(signal: Signal) -> dict[str, str]:
    metric = signal.metric
    return {"metric": metric.metric_name, "processor": metric.processor_name, "version": metric.processor_version}


def _concerned(trouble: Trouble, now: Now) -> list[Signal]:
    """Return the signals a trouble keeps from being measured as usual, the ones that stand for a folder first."""
    keys = set(trouble.folders)
    found = [
        signal
        for signal in now.signals.values()
        if trouble.metric in {None, signal.metric.metric_name} and keys & set(signal.folders)
    ]
    leading = {id(now.leading(key)) for key in keys}
    return sorted(found, key=lambda signal: id(signal) not in leading)


def began(trouble: Trouble, folders: Sequence[str], newest: Mapping[str, dict[str, Any]]) -> float | None:
    """Return since when. Silence begins with the last file, and its history knows that better than a counter."""
    if trouble.kind == Kind.SILENT:
        ends = [_seconds(newest[key]["at"]) for key in folders if key in newest]
        last = max((end for end in ends if end is not None), default=None)
        if last is not None and abs(last - trouble.since) <= _SAME:
            return last
    return trouble.since or None


def _seconds(at: object) -> float | None:
    """Return a time of the history in seconds since 1970."""
    try:
        time_ = datetime.fromisoformat(str(at))
    except ValueError:
        return None
    return (time_ if time_.tzinfo else time_.replace(tzinfo=UTC)).timestamp()


def _compared(trouble: Trouble, signal: Signal | None, own: Sequence[str], now: Now, period: Period) -> dict[str, Any]:
    """Add the course of the value, what it was before, and how the places do where all is well."""
    if signal is None:
        return {"value": None, "usual": None, "values": [], "others": others(np.zeros((0, 0)), [])}
    away = {key for one in now.troubles for key in one.folders}
    well = [i for i, key in enumerate(signal.folders) if key not in away]
    latest = [latest_of(signal.day[i][-_LAST_HOUR:]) for i in well]
    return {
        "kind_of_value": signal.kind,
        "unit": signal.course.unit,
        **_affected(trouble, signal, own, period),
        "others": others(period.curves(signal.course, [signal.folders[i] for i in well]), latest),
    }


def _affected(trouble: Trouble, signal: Signal, own: Sequence[str], period: Period) -> dict[str, Any]:
    """Return the value of the places where something is wrong, and what it was before when that is what is wrong."""
    figures = signal.figures(own)
    found = {**figures, "values": plain(period.curve(signal.course, own))}
    if trouble.kind != Kind.DRIFTING or not figures["usual"]:
        return found
    begin = int(trouble.since) // 60

    def course(end: int, steps: int) -> Numbers:
        totals, counts = signal.course.steps(own, end, CHANGE_STEP, steps)
        return means(totals.sum(axis=0), counts.sum(axis=0))

    steps = max(1, (signal.until - begin) // CHANGE_STEP)
    after = course(begin + steps * CHANGE_STEP, steps)
    return {**found, **change(course(begin, _STEPS_BEFORE), after, figures["usual"])}


def _counted(trouble: Trouble, now: Now, start: float | None) -> dict[str, Any]:
    """Add how many files failed over time, or how many did not come."""
    if trouble.kind == Kind.SILENT:
        return rhythm(now.recent, trouble.folders, start or trouble.since, now.at)
    if trouble.kind != Kind.FAILING:
        return {}
    owner = {folder.key: folder.processor for folder in now.folders}
    processor = owner[trouble.folders[0]]
    has_worked = {key for side in _sides(now.recent) for key, row in side.items() if any(row)}
    groups = {
        folder.key: place_of(folder).group
        for folder in now.folders
        if folder.processor == processor and folder.key in has_worked
    }
    is_one = all(owner[key] == processor for key in trouble.folders)
    failing = {key for one in now.troubles if one.kind == Kind.FAILING for key in one.folders}
    found = elsewhere(trouble.folders, groups) if is_one else None
    if found:
        found["wrong"] = sum(1 for key, group in groups.items() if group == found["group"] and key in failing)
    return {"failures": failures(now.recent, trouble.folders, trouble.since), "elsewhere": found}


def _sides(recent: FolderCourses | None) -> list[dict[str, list[int | None]]]:
    return [recent.completed, recent.failed] if recent else []


def in_signal(
    trouble: Trouble, signal: Signal, keys: Sequence[str], now: Now, period: Period, newest: Mapping[str, Any]
) -> dict[str, Any]:
    """Say of some places of one signal what a trouble does there. It may concern other processors as well."""
    own = replace(trouble, folders=tuple(keys))
    start = began(own, keys, newest)
    counts = worked_since(now.recent, keys, trouble.since) if trouble.kind == Kind.FAILING else {}
    return {
        "kind": trouble.kind,
        "folders": list(keys),
        "since": start,
        **_affected(own, signal, keys, period),
        **counts,
        **_counted(own, now, start),
    }
