"""Everything that is measured: how each signal does, what needs somebody, and whether the machine keeps up.

A signal is one metric of one processor. It is measured in one folder or in hundreds of them.
"""

from __future__ import annotations

import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

import numpy as np

from src.utils.logging import get_logger
from src.visualization.services.attention import Course, Kind, Source, Trouble, joined, trouble_of
from src.visualization.services.signal_store import (
    MINUTES,
    STEP,
    Numbers,
    SignalCourse,
    means,
    outside_since,
    usual,
    usual_share,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from src.setup.review import Folder
    from src.visualization.discovery import DiscoveryService, MetricInfo
    from src.visualization.services.file_history import FileHistory
    from src.visualization.services.pipeline_stats import FolderCourses, PipelineStats

logger = get_logger(__name__)

# What is wrong now does not depend on the period somebody looks at, so it has a period of its own.
_NOW_SECONDS = 6 * 3600
_NOW_STEP = 120
_STEPS = 60  # points of a curve
_DAY_STEPS = MINUTES // STEP
_FRESH_SECONDS = 10.0  # Many screens ask for the same.
_MOST_FAILED = 200
_MOST_READ = 20_000  # documents for one answer; the rest follows with the next ones
_FEWEST_READ = 100  # of one metric
_BEHIND_MINUTES = 5
_NEWEST = 3

Key = tuple[str, str]  # processor and metric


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
class _Signal:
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
        return self.metric.processor_name, self.metric.metric_name

    def figures(self, folders: Sequence[str]) -> dict[str, Any]:
        """Return the value now and the usual range, for one folder or for several together."""
        if len(folders) == 1:
            row = self.folders.index(folders[0])
            day, (low, high) = self.day[row], self.usual[row]
        else:
            totals, counts = self.course.steps(folders, self.until, STEP, _DAY_STEPS)
            day, ((low, high),) = _day_of(
                self.kind, totals.sum(axis=0, keepdims=True), counts.sum(axis=0, keepdims=True)
            )
            day = day[0]
        known = day[~np.isnan(day)]
        return {
            "value": _short(float(known[-1])) if len(known) else None,
            "usual": None if np.isnan(low) else [_short(float(low)), _short(float(high))],
        }


@dataclass(frozen=True)
class _Now:
    """What is known at a moment."""

    at: float
    folders: list[Folder]
    signals: dict[Key, _Signal]
    is_complete: bool
    recent: FolderCourses | None
    troubles: list[Trouble]

    def leading(self, processor: str | None) -> _Signal | None:
        """Return the metric that stands for a processor: the one it names, otherwise a number, a share or names."""
        own = [signal for signal in self.signals.values() if signal.metric.processor_name == processor]
        named = next((folder.leading for folder in self.folders if folder.processor == processor), "")

        def rank(signal: _Signal) -> tuple[bool, int, str]:
            name = signal.metric.metric_name
            return name != named, ("number", "share", "names").index(signal.kind), name

        return min(own, key=rank, default=None)


class SignalService:
    """Puts together what the storage, Prometheus, the settings and the history of files know."""

    def __init__(
        self,
        stats: PipelineStats,
        folders: Callable[[], Sequence[Folder]],
        clients_up: Callable[[], dict[str, bool]],
        discovery: Callable[[], DiscoveryService | None],
        history: Callable[[], FileHistory | None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._stats = stats
        self._folders = folders
        self._clients_up = clients_up
        self._discovery = discovery
        self._history = history
        self._clock = clock
        self._lock = threading.Lock()
        self._courses: dict[tuple[str, str, str], SignalCourse] = {}
        self._now: _Now | None = None
        self._answers: dict[int, dict[str, Any]] = {}

    def describe(self, seconds: int) -> dict[str, Any]:
        """Return everything the control center shows, with curves over the last ``seconds``."""
        with self._lock:
            now = self._current()
            if seconds not in self._answers:
                self._answers[seconds] = self._answer(now, seconds)
            return self._answers[seconds]

    def values(
        self,
        seconds: int,
        *,
        processor: str | None = None,
        metric: str | None = None,
        group: str | None = None,
        folder: str | None = None,
    ) -> dict[str, Any]:
        """Return one row for every folder of a metric, or of a group with the metric that stands for each folder.

        For a single folder there is one row for each of its metrics, the one that stands for it first.
        """
        with self._lock:
            now = self._current()
            period = _Period.of(now.at, seconds)
            since = {(key, one.metric): one.since for one in now.troubles for key in one.folders}
            rows = []
            for signal in now.signals.values():
                if metric and signal.metric.metric_name != metric:
                    continue
                if processor and signal.metric.processor_name != processor:
                    continue
                is_leading = now.leading(signal.metric.processor_name) is signal
                if not (metric or folder or is_leading):
                    continue
                own = [
                    one.key
                    for one in now.folders
                    if one.processor == signal.metric.processor_name
                    and group in {None, place_of(one).group}
                    and folder in {None, one.key}
                ]
                curves = period.curves(signal.course, own)
                rows += [
                    {
                        "folder": key,
                        "processor": signal.metric.processor_name,
                        "metric": signal.metric.metric_name,
                        "kind": signal.kind,
                        "unit": signal.course.unit,
                        "name": signal.course.leading,
                        "is_leading": is_leading,
                        **signal.figures([key]),
                        "since": since.get((key, None)) or since.get((key, signal.metric.metric_name)),
                        "values": _plain(curve),
                    }
                    for key, curve in zip(own, curves, strict=True)
                ]
            return {"times": period.times, "rows": rows, "complete": now.is_complete}

    def _current(self) -> _Now:
        at = self._clock()
        if self._now is None or at - self._now.at >= _FRESH_SECONDS:
            self._now, self._answers = self._read(at), {}
        return self._now

    def _read(self, at: float) -> _Now:
        folders = [folder for folder in self._folders() if folder.processor]
        signals, is_complete = self._signals(folders, at)
        recent = self._stats.by_folder(_NOW_SECONDS, _NOW_STEP, at)
        troubles = joined(self._troubles(folders, recent, signals, at), [_as_source(folder) for folder in folders])
        return _Now(at, folders, signals, is_complete, recent, troubles)

    def _signals(self, folders: Sequence[Folder], at: float) -> tuple[dict[Key, _Signal], bool]:
        """Read what is new of every metric. Without a storage nothing is known."""
        discovery = self._discovery()
        if discovery is None:
            return {}, False
        try:
            found = discovery.discover_metrics_from_minio(refresh=True, time_range_minutes=MINUTES)
            used = {folder.processor for folder in folders}
            newest = _newest_versions([metric for metric in found if metric.processor_name in used and _kind(metric)])
            most = max(_FEWEST_READ, _MOST_READ // max(1, len(newest)))
            is_complete = True
            signals = {}
            for metric in newest:
                name = (metric.processor_name, metric.processor_version, metric.metric_name)
                course = self._courses.setdefault(name, SignalCourse())
                course.forget(at - 2 * MINUTES * 60)
                windows, is_all = discovery.new_windows(metric, MINUTES, course.known, most)
                course.add(windows)
                is_complete = is_complete and is_all
                own = [folder.key for folder in folders if folder.processor == metric.processor_name]
                until = int(at) // 60
                kind = _kind(metric) or ""
                day, range_ = _day_of(kind, *course.steps(own, until, STEP, _DAY_STEPS))
                signal = _Signal(metric, kind, course, own, until, day, range_)
                signals[signal.key] = signal
        except Exception as error:
            logger.warning("What was measured cannot be read: %s", error)
            return {}, False
        return signals, is_complete

    def _troubles(
        self, folders: Sequence[Folder], recent: FolderCourses | None, signals: Mapping[Key, _Signal], at: float
    ) -> list[Trouble]:
        found = []
        away = [client for client, is_up in self._clients_up().items() if not is_up]
        for client in away:
            keys = tuple(folder.key for folder in folders if folder.client == client)
            if keys:
                found.append(Trouble(Kind.UNREACHABLE, keys, 0, scope="client", name=client))
        if recent is not None:
            for folder in folders:
                if folder.client in away:
                    continue  # Of course nothing comes from there.
                if trouble := trouble_of(folder.key, _course(recent, folder.key), recent.times, _NOW_STEP):
                    found.append(trouble)
        # Where files fail or do not come, a strange value is no news of its own.
        known = {key for trouble in found for key in trouble.folders}
        return [*found, *(one for one in _drifting(signals.values(), at) if one.folders[0] not in known)]

    def _answer(self, now: _Now, seconds: int) -> dict[str, Any]:
        period = _Period.of(now.at, seconds)
        failed, newest = self._files()
        load = self._stats.load()
        finished = _finished(now.recent)
        per_minute = finished / 10 if finished is not None else None
        behind = load.waiting / per_minute if load.waiting and per_minute else None
        return {
            "available": now.recent is not None,
            "complete": now.is_complete,
            "times": period.times,
            "signals": [_described(signal, now, period) for signal in now.signals.values()],
            "folders": [_folder(folder, now, newest) for folder in now.folders],
            "attention": [_explained(trouble, now, period, failed, newest) for trouble in now.troubles],
            "newest": _newest_files(now, newest),
            "load": {
                **asdict(load),
                "per_minute": per_minute,
                "behind_minutes": behind if behind is not None and behind >= _BEHIND_MINUTES else None,
            },
        }

    def _files(self) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        """Return the newest failed files, and the newest finished one of every folder, as far as they are known."""
        history = self._history()
        if history is None:
            return [], {}
        try:
            return history.find(state="failed", limit=_MOST_FAILED).files, history.newest_by_folder()
        except Exception as error:
            logger.warning("The files cannot be read: %s", error)
            return [], {}


@dataclass(frozen=True)
class _Period:
    """The time a curve covers, in steps of the same length."""

    end: int  # minutes since 1970
    step: int

    @classmethod
    def of(cls, at: float, seconds: int) -> _Period:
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


def _kind(metric: MetricInfo) -> str | None:
    """Say how a metric is shown. Places have no course."""
    kinds = set(metric.aggregation_types)
    if kinds & {"SCATTER_ELLIPSE", "DENSITY_MAP"}:
        return None
    if (metric.summary or {}).get("avg") is not None:
        return "share" if "RATE" in kinds and "STATS" not in kinds else "number"
    return "names" if "TALLY" in kinds else None


def _day_of(kind: str, totals: Numbers, counts: Numbers) -> tuple[Numbers, Numbers]:
    """Return the means of a day and what is usual, one row for each folder."""
    day = means(totals, counts)
    return day, usual(day) if kind == "number" else usual_share(totals, counts)


def _newest_versions(found: Sequence[MetricInfo]) -> list[MetricInfo]:
    """Keep the version of every metric that measured last."""
    kept: dict[Key, MetricInfo] = {}
    for metric in found:
        key = metric.processor_name, metric.metric_name
        if key not in kept or _measured_at(metric) > _measured_at(kept[key]):
            kept[key] = metric
    return [kept[key] for key in sorted(kept, key=lambda key: (key[1], key[0]))]


def _measured_at(metric: MetricInfo) -> str:
    return (metric.artifact_key or "").split("/", 3)[-1]


def _drifting(signals: Iterable[_Signal], at: float) -> list[Trouble]:
    """Find the numbers that are outside of their usual range. A share of a few files says too little for that."""
    first = int(at) // 60 - STEP * _DAY_STEPS
    found = []
    for signal in signals:
        if signal.kind != "number":
            continue
        for key, values, (low, high) in zip(signal.folders, signal.day, signal.usual, strict=True):
            begin = outside_since(values, low, high)
            if begin is not None:
                since = 60.0 * (first + begin * STEP)
                found.append(Trouble(Kind.DRIFTING, (key,), since, metric=signal.metric.metric_name))
    return found


def _described(signal: _Signal, now: _Now, period: _Period) -> dict[str, Any]:
    metric, own = signal.metric, set(signal.folders)
    about = {None, metric.metric_name}
    wrong = [trouble for trouble in now.troubles if own & set(trouble.folders) and trouble.metric in about]
    return {
        "metric": metric.metric_name,
        "processor": metric.processor_name,
        "version": metric.processor_version,
        "kind": signal.kind,
        "unit": signal.course.unit,
        "name": signal.course.leading,
        "is_leading": now.leading(metric.processor_name) is signal,
        **signal.figures(signal.folders),
        "values": _plain(period.curve(signal.course, signal.folders)),
        "folders": len(own),
        "wrong": len({key for trouble in wrong for key in trouble.folders} & own),
        "since": min((trouble.since for trouble in wrong if trouble.since), default=None),
    }


def _folder(folder: Folder, now: _Now, newest: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    place = place_of(folder)
    trouble = next((one for one in now.troubles if folder.key in one.folders), None)
    course = _course(now.recent, folder.key) if now.recent else None
    known = (
        [
            None if done is None or failed is None else done + failed
            for done, failed in zip(course.completed, course.failed, strict=True)
        ]
        if course
        else []
    )
    busy = [i for i, count in enumerate(known) if count]
    if trouble:
        state = str(trouble.kind)
    elif not any(count is not None for count in known):
        state = "unknown"
    else:
        state = "well" if busy else "idle"
    seen = now.recent.times[busy[-1]] if now.recent and busy else None
    return {
        "key": folder.key,
        "name": place.name,
        "group": place.group,
        "path": f"{folder.client}:{folder.remote_path}" if folder.client else folder.path,
        "processor": folder.processor,
        "state": state,
        "metric": trouble.metric if trouble else None,
        "since": trouble.since or None if trouble else None,
        "last": newest[folder.key]["at"] if folder.key in newest else seen,
    }


def _explained(
    trouble: Trouble,
    now: _Now,
    period: _Period,
    failed: Sequence[dict[str, Any]],
    newest: Mapping[str, dict[str, Any]],
) -> dict[str, Any]:
    """Add what there is to see: the newest file that failed and why, or the course until it stopped."""
    by_key = {folder.key: folder for folder in now.folders}
    processors = {by_key[key].processor for key in trouble.folders}
    processor = by_key[trouble.folders[0]].processor
    signal = now.signals.get((str(processor), trouble.metric)) if trouble.metric else now.leading(processor)
    own = [file for file in failed if trouble.kind == Kind.FAILING and file["folder"] in trouble.folders]
    reasons = Counter(file["error"] for file in own if file["error"])
    same = [key for key in trouble.folders if by_key[key].processor == processor]
    last = max((newest[key] for key in same if key in newest), key=lambda file: str(file["at"]), default=None)
    return {
        **asdict(trouble),
        "since": trouble.since or None,
        "processor": processor if len(processors) == 1 else None,
        "metric": signal.metric.metric_name if signal else None,
        "reason": reasons.most_common(1)[0][0] if reasons else None,
        "file": own[0] if own else last,
        **(signal.figures(same) if signal else {"value": None, "usual": None}),
        "values": _plain(period.curve(signal.course, same)) if signal else [],
    }


def _newest_files(now: _Now, newest: Mapping[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the newest file of a few processors with what is measured there, to be shown while all is well."""
    by_key = {folder.key: folder for folder in now.folders}
    found: dict[str, dict[str, Any]] = {}
    for file in sorted(newest.values(), key=lambda file: str(file["at"]), reverse=True):
        folder = by_key.get(file["folder"])
        signal = now.leading(folder.processor) if folder else None
        if folder and signal and str(folder.processor) not in found and folder.key in signal.folders:
            found[str(folder.processor)] = {
                "file": file,
                "folder": folder.key,
                "processor": folder.processor,
                "metric": signal.metric.metric_name,
                **signal.figures([folder.key]),
            }
    return list(found.values())[:_NEWEST]


def _course(courses: FolderCourses, key: str) -> Course:
    """Return what a folder did. One that is not listed finished nothing, provided the pipeline reported."""
    nothing = [0 if is_up else None for is_up in courses.was_up]
    return Course(courses.completed.get(key, nothing), courses.failed.get(key, nothing))


def _as_source(folder: Folder) -> Source:
    return Source(folder.key, folder.processor, place_of(folder).group, folder.client)


def _finished(recent: FolderCourses | None) -> int | None:
    """Return how many files were finished in the last ten minutes."""
    if recent is None:
        return None
    last = 600 // _NOW_STEP
    return sum(
        count or 0 for side in (recent.completed, recent.failed) for row in side.values() for count in row[-last:]
    )


def _short(value: float | None) -> float | None:
    """Six digits are more than anybody sees, and half of what would be sent."""
    return None if value is None else float(f"{value:.6g}")


def _plain(values: Numbers) -> list[float | None]:
    return [None if np.isnan(value) else _short(float(value)) for value in values]
