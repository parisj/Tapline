"""Everything that is measured: how each signal does, what needs somebody, and whether the machine keeps up.

A signal is one metric of one processor. It is measured in one folder or in hundreds of them.
"""

from __future__ import annotations

import threading
import time
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

import numpy as np

from src.utils.logging import get_logger
from src.visualization.services.attention import Course, Kind, Source, Trouble, joined, trouble_of
from src.visualization.services.causes import began, explained, in_signal, name_of
from src.visualization.services.evidence import pace, plain
from src.visualization.services.signal_state import DAY_STEPS, Key, Now, Period, Signal, day_of, latest_of, place_of
from src.visualization.services.signal_store import MINUTES, STEP, SignalCourse, outside_from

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
_FRESH_SECONDS = 10.0  # Many screens ask for the same.
_MOST_FAILED = 200
_MOST_READ = 20_000  # documents for one answer; the rest follows with the next ones
_FEWEST_READ = 100  # of one metric
_BEHIND_MINUTES = 5
_CURRENT_STEPS = _NOW_SECONDS // 60 // STEP  # after that a folder counts as not in use


_Files = tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]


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
        self._now: Now | None = None
        self._answers: dict[int, dict[str, Any]] = {}
        self._newest: _Files | None = None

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

        For a single folder there is one row for each of its metrics, the one that stands for it first. ``affected``
        says of every trouble what it does to the metric that was asked for, in its own places alone.
        """
        with self._lock:
            now = self._current()
            period = Period.of(now.at, seconds)
            since = {(key, one.metric): one.since for one in now.troubles for key in one.folders}
            groups = {folder.key: place_of(folder).group for folder in now.folders}
            newest = self._files()[1] if metric or folder else {}
            rows, affected = [], []
            for signal in now.signals.values():
                if metric and signal.metric.metric_name != metric:
                    continue
                if processor and signal.metric.processor_name != processor:
                    continue
                own = [
                    key
                    for key in signal.folders
                    if group in {None, groups[key]}
                    and folder in {None, key}
                    and (metric or folder or now.leading(key) is signal)
                ]
                curves = period.curves(signal.course, own)
                rows += [
                    {
                        "folder": key,
                        "processor": signal.metric.processor_name,
                        "version": signal.metric.processor_version,
                        "metric": signal.metric.metric_name,
                        "kind": signal.kind,
                        "unit": signal.course.unit,
                        "name": signal.course.leading,
                        "is_leading": now.leading(key) is signal,
                        **signal.figures([key]),
                        "since": since.get((key, None)) or since.get((key, signal.metric.metric_name)),
                        "values": plain(curve),
                    }
                    for key, curve in zip(own, curves, strict=True)
                ]
                if not metric and not folder:
                    continue
                for trouble in now.troubles:
                    keys = [key for key in own if key in trouble.folders]
                    if keys and trouble.metric in {None, signal.metric.metric_name}:
                        found = in_signal(trouble, signal, keys, now, period, newest)
                        affected.append({**name_of(signal), **found})
            return {"times": period.times, "rows": rows, "affected": affected, "complete": now.is_complete}

    def _current(self) -> Now:
        at = self._clock()
        if self._now is None or at - self._now.at >= _FRESH_SECONDS:
            self._now, self._answers, self._newest = self._read(at), {}, None
        return self._now

    def _read(self, at: float) -> Now:
        folders = [folder for folder in self._folders() if folder.processor]
        signals, is_complete = self._signals(folders, at)
        # Its steps begin at full minutes, so that a problem began at the same time whenever somebody looks.
        recent = self._stats.by_folder(_NOW_SECONDS, _NOW_STEP, at - at % _NOW_STEP)
        troubles = joined(self._troubles(folders, recent, signals), [_as_source(folder) for folder in folders])
        return Now(at, folders, signals, is_complete, recent, troubles)

    def _signals(self, folders: Sequence[Folder], at: float) -> tuple[dict[Key, Signal], bool]:
        """Read what is new of every metric. Without a storage nothing is known."""
        discovery = self._discovery()
        if discovery is None:
            return {}, False
        try:
            found = discovery.discover_metrics_from_minio(refresh=True, time_range_minutes=MINUTES)
            versions = _versions_in_use(folders, found)
            shown = [metric for metric in found if _name_of(metric) in versions.values() and _kind(metric)]
            most = max(_FEWEST_READ, _MOST_READ // max(1, len(shown)))
            is_complete = True
            signals = {}
            for metric in sorted(shown, key=lambda one: (one.metric_name, _name_of(one))):
                name = (metric.processor_name, metric.processor_version, metric.metric_name)
                course = self._courses.setdefault(name, SignalCourse())
                course.forget(at - 2 * MINUTES * 60)
                windows, is_all = discovery.new_windows(metric, MINUTES, course.known, most)
                course.add(windows)
                is_complete = is_complete and is_all
                own = [key for key, name in versions.items() if name == _name_of(metric)]
                until = int(at) // 60
                kind = _kind(metric) or ""
                day, range_ = day_of(kind, *course.steps(own, until, STEP, DAY_STEPS))
                signal = Signal(metric, kind, course, own, until, day, range_)
                signals[signal.key] = signal
        except Exception as error:
            logger.warning("What was measured cannot be read: %s", error)
            return {}, False
        return signals, is_complete

    def _troubles(
        self, folders: Sequence[Folder], recent: FolderCourses | None, signals: Mapping[Key, Signal]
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
        return [*found, *(one for one in _drifting(signals.values()) if one.folders[0] not in known)]

    def _answer(self, now: Now, seconds: int) -> dict[str, Any]:
        period = Period.of(now.at, seconds)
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
            "attention": [explained(trouble, now, period, failed, newest) for trouble in now.troubles],
            "pace": pace(now.recent),
            "load": {
                **asdict(load),
                "per_minute": per_minute,
                "behind_minutes": behind if behind is not None and behind >= _BEHIND_MINUTES else None,
                "is_stuck": bool(load.waiting and load.waited and finished == 0),
            },
        }

    def _files(self) -> _Files:
        """Return what the history knows of the newest files. It is asked once for as long as an answer is fresh."""
        if self._newest is None:
            self._newest = self._read_files()
        return self._newest

    def _read_files(self) -> _Files:
        """Return the newest failed files, and the newest finished one of every folder, as far as they are known."""
        history = self._history()
        if history is None:
            return [], {}
        try:
            return history.find(state="failed", limit=_MOST_FAILED).files, history.newest_by_folder()
        except Exception as error:
            logger.warning("The files cannot be read: %s", error)
            return [], {}


def _kind(metric: MetricInfo) -> str | None:
    """Say how a metric is shown. Places have no course."""
    kinds = set(metric.aggregation_types)
    if kinds & {"SCATTER_ELLIPSE", "DENSITY_MAP"}:
        return None
    if (metric.summary or {}).get("avg") is not None:
        return "share" if "RATE" in kinds and "STATS" not in kinds else "number"
    return "names" if "TALLY" in kinds else None


def _name_of(metric: MetricInfo) -> tuple[str, str]:
    return metric.processor_name, metric.processor_version


def _versions_in_use(folders: Sequence[Folder], found: Sequence[MetricInfo]) -> dict[str, tuple[str, str]]:
    """Return the processor and version whose measurements count for each folder: only those are made in the same way.

    That is the version in its settings. As long as nothing was measured with it, it is the one that measured last.
    """
    newest: dict[str, MetricInfo] = {}
    for metric in found:
        known = newest.get(metric.processor_name)
        if known is None or _measured_at(metric) > _measured_at(known):
            newest[metric.processor_name] = metric
    measured = {_name_of(metric) for metric in found}
    in_use = {}
    for folder in folders:
        wanted = str(folder.processor), str(folder.version)
        if wanted in measured:
            in_use[folder.key] = wanted
        elif wanted[0] in newest:
            in_use[folder.key] = _name_of(newest[wanted[0]])
    return in_use


def _measured_at(metric: MetricInfo) -> str:
    """Return the place in time of the newest window, which is the end of its key without what tells it from others."""
    return (metric.artifact_key or "").split("/", 3)[-1].rsplit("-", 1)[0]


def _drifting(signals: Iterable[Signal]) -> list[Trouble]:
    """Find the numbers that are outside of their usual range. A share of a few files says too little for that."""
    found = []
    for signal in signals:
        if signal.kind != "number":
            continue
        for key, values, (low, high) in zip(signal.folders, signal.day, signal.usual, strict=True):
            known = values[-_CURRENT_STEPS:]  # What was odd before the end of work is over.
            now = latest_of(known)
            if np.isnan(low) or np.isnan(now) or low <= now <= high:
                continue
            begin = outside_from(signal.course, key, signal.until, low, high)
            if begin is not None:
                found.append(Trouble(Kind.DRIFTING, (key,), 60.0 * begin, metric=signal.metric.metric_name))
    return found


def _described(signal: Signal, now: Now, period: Period) -> dict[str, Any]:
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
        "is_leading": bool(signal.folders) and now.leading(signal.folders[0]) is signal,
        **signal.figures(signal.folders),
        "values": plain(period.curve(signal.course, signal.folders)),
        "folders": len(own),
        "wrong": len({key for trouble in wrong for key in trouble.folders} & own),
        "since": min((trouble.since for trouble in wrong if trouble.since), default=None),
    }


def _folder(folder: Folder, now: Now, newest: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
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
    leading = now.leading(folder.key)
    return {
        "key": folder.key,
        "name": place.name,
        "group": place.group,
        "path": f"{folder.client}:{folder.remote_path}" if folder.client else folder.path,
        "processor": folder.processor,
        "version": leading.metric.processor_version if leading else folder.version,
        "state": state,
        "metric": trouble.metric if trouble else None,
        "since": began(trouble, [folder.key], newest) if trouble else None,
        "last": newest[folder.key]["at"] if folder.key in newest else seen,
    }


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
