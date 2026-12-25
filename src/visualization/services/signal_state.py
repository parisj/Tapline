"""What is known at a moment: every signal in its folders, what is wrong, and the period somebody looks at."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

import numpy as np

from src.visualization.services.evidence import short
from src.visualization.services.signal_store import MINUTES, STEP, Numbers, SignalCourse, means, usual, usual_share

if TYPE_CHECKING:
    from collections.abc import Sequence

    from src.setup.review import Folder
    from src.visualization.discovery import MetricInfo
    from src.visualization.services.attention import Trouble
    from src.visualization.services.pipeline_stats import FolderCourses

DAY_STEPS = MINUTES // STEP
_STEPS = 60  # points of a curve

Key = tuple[str, str, str]  # processor, its version and metric


@dataclass(frozen=True)
class Place:
    """How a folder is called and what it belongs to, read from its path: input/<group>/<name>."""

    name: str
    group: str | None


def place_of(folder: Folder) -> Place:
    """Folders on another device belong together by the device."""
    if folder.client:
        return Place(PurePosixPath(folder.remote_path or folder.path).name or folder.key, folder.client)
    parts = PurePosixPath(folder.path).parts
    return Place(parts[-1] if parts else folder.key, parts[-2] if len(parts) > 2 else None)


@dataclass(frozen=True)
class Signal:
    """A metric with its course in every folder, and what is usual there."""

    metric: MetricInfo
    kind: str  # number, share or names
    course: SignalCourse
    folders: list[str]
    until: int  # minutes since 1970
    day: Numbers  # means of the 24 hours before, in steps of ten minutes, one row for each folder
    usual: Numbers

    @property
    def key(self) -> Key:
        return self.metric.processor_name, self.metric.processor_version, self.metric.metric_name

    def figures(self, folders: Sequence[str]) -> dict[str, Any]:
        """Return the value now and the usual range, for one folder or for several together."""
        if len(folders) == 1:
            row = self.folders.index(folders[0])
            day, (low, high) = self.day[row], self.usual[row]
        else:
            totals, counts = self.course.steps(folders, self.until, STEP, DAY_STEPS)
            day, ((low, high),) = day_of(
                self.kind, totals.sum(axis=0, keepdims=True), counts.sum(axis=0, keepdims=True)
            )
            day = day[0]
        known = day[~np.isnan(day)]
        return {
            "value": short(float(known[-1])) if len(known) else None,
            "usual": None if np.isnan(low) else [short(float(low)), short(float(high))],
        }


@dataclass(frozen=True)
class Now:
    """What is known at a moment."""

    at: float
    folders: list[Folder]
    signals: dict[Key, Signal]
    is_complete: bool
    recent: FolderCourses | None
    troubles: list[Trouble]

    @cached_property
    def _leading(self) -> dict[str, Signal]:
        """The metric that stands for each folder: the one its processor names, otherwise a number, a share or names."""
        named = {folder.key: folder.leading for folder in self.folders}
        found: dict[str, Signal] = {}

        def rank(signal: Signal, folder: str) -> tuple[bool, int, str]:
            name = signal.metric.metric_name
            return name != named[folder], ("number", "share", "names").index(signal.kind), name

        for signal in self.signals.values():
            for folder in signal.folders:
                if folder not in found or rank(signal, folder) < rank(found[folder], folder):
                    found[folder] = signal
        return found

    def leading(self, folder: str) -> Signal | None:
        """Return the metric that stands for a folder."""
        return self._leading.get(folder)

    def of(self, folder: str, metric: str) -> Signal | None:
        """Return a metric of a folder."""
        own = (one for one in self.signals.values() if one.metric.metric_name == metric and folder in one.folders)
        return next(own, None)


@dataclass(frozen=True)
class Period:
    """The time a curve covers, in steps of the same length."""

    end: int  # minutes since 1970
    step: int

    @classmethod
    def of(cls, at: float, seconds: int) -> Period:
        return cls(int(at) // 60, max(1, seconds // 60 // _STEPS))

    @property
    def times(self) -> list[int]:
        """The ends of the steps, in seconds."""
        return [60 * (self.end - self.step * (_STEPS - 1 - i)) for i in range(_STEPS)]

    def curves(self, course: SignalCourse, folders: Sequence[str]) -> Numbers:
        """Return one curve for each folder."""
        return means(*course.steps(folders, self.end, self.step, _STEPS))

    def curve(self, course: SignalCourse, folders: Sequence[str]) -> Numbers:
        """Return one curve for all of them together."""
        totals, counts = course.steps(folders, self.end, self.step, _STEPS)
        return means(totals.sum(axis=0), counts.sum(axis=0))


def day_of(kind: str, totals: Numbers, counts: Numbers) -> tuple[Numbers, Numbers]:
    """Return the means of a day and what is usual, one row for each folder."""
    day = means(totals, counts)
    return day, usual(day) if kind == "number" else usual_share(totals, counts)


def latest_of(values: Numbers) -> float:
    """Return the last value that is known, or NaN."""
    known = values[~np.isnan(values)]
    return float(known[-1]) if len(known) else float("nan")
