"""The whole facility in one answer: every station, what needs somebody, and whether the machine keeps up."""

from __future__ import annotations

import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from statistics import median
from typing import TYPE_CHECKING, Any

from src.utils.logging import get_logger
from src.visualization.services.attention import (
    Course,
    Episode,
    Kind,
    Station,
    Trouble,
    episodes,
    joined,
    linked,
    trouble_of,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from src.setup.review import Folder
    from src.visualization.services.file_history import FileHistory
    from src.visualization.services.pipeline_stats import PipelineStats, StationCourses

logger = get_logger(__name__)

# What is wrong now does not depend on the period somebody looks at, so it has a period of its own.
_NOW_SECONDS = 6 * 3600
_NOW_STEP = 120
_LONG_STEP = 300
_STEPS = 60
_FRESH_SECONDS = 10.0  # Many screens ask for the same.
_MOST_FAILED = 200
_MOST_REASONS = 3
_MOST_SHOWN = 3
_BEHIND_MINUTES = 5


@dataclass(frozen=True)
class Place:
    """How a station is called and what it belongs to, read from its folder: input/<group>/<name>."""

    name: str
    group: str | None


def place_of(folder: Folder) -> Place:
    """Folders on another device belong together by the device."""
    if folder.client:
        return Place(PurePosixPath(folder.remote_path or folder.path).name or folder.key, folder.client)
    parts = PurePosixPath(folder.path).parts
    return Place(parts[-1] if parts else folder.key, parts[-2] if len(parts) > 2 else None)


class StationService:
    """Puts together what Prometheus, the settings and the history of files know about the stations."""

    def __init__(
        self,
        stats: PipelineStats,
        folders: Callable[[], Sequence[Folder]],
        clients_up: Callable[[], dict[str, bool]],
        history: Callable[[], FileHistory | None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._stats = stats
        self._folders = folders
        self._clients_up = clients_up
        self._history = history
        self._clock = clock
        self._lock = threading.Lock()
        self._kept: dict[int, tuple[float, dict[str, Any]]] = {}

    def describe(self, seconds: int) -> dict[str, Any]:
        """Return everything the overview shows for the last ``seconds``."""
        with self._lock:
            now = self._clock()
            at, answer = self._kept.get(seconds, (float("-inf"), {}))
            if now - at >= _FRESH_SECONDS:
                answer = self._read(seconds, now)
                self._kept[seconds] = now, answer
            return answer

    def _read(self, seconds: int, now: float) -> dict[str, Any]:
        folders = [folder for folder in self._folders() if folder.processor]
        step = max(60, seconds // _STEPS)
        shown = self._stats.by_station(seconds, step, now)
        recent = self._stats.by_station(_NOW_SECONDS, _NOW_STEP, now)
        load = self._stats.load()
        troubles = self._troubles(folders, recent)
        failed, newest = self._files()
        happened = _happened(folders, recent, self._before(seconds, now))
        finished = _finished(recent)
        per_minute = finished / 10 if finished is not None else None
        behind = load.waiting / per_minute if load.waiting and per_minute else None
        return {
            "available": shown is not None,
            "step": step,
            "times": shown.times if shown else [],
            "stations": [
                {
                    **self._station(folder, shown, troubles),
                    "newest": newest.get(folder.key),
                    "still": _still(happened.get(folder.key, []), now - seconds, now) if recent else None,
                    **_failures([file for file in failed if file["folder"] == folder.key]),
                }
                for folder in folders
            ],
            "episodes": _by_line(folders, happened),
            "attention": _explained(troubles, folders, failed, newest),
            "load": {
                **asdict(load),
                "per_minute": per_minute,
                "usually": _usually(recent),
                "behind_minutes": behind if behind is not None and behind >= _BEHIND_MINUTES else None,
            },
        }

    def _files(self) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        """Return the newest failed files, and the newest finished one of every folder, as far as they are known."""
        history = self._history()
        if history is None:
            return [], {}
        try:
            failed = history.find(state="failed", limit=_MOST_FAILED).files
            return failed, history.newest_by_folder()
        except Exception as error:
            logger.warning("The overview has no pictures and reasons: %s", error)
            return [], {}

    def _troubles(self, folders: Sequence[Folder], recent: StationCourses | None) -> list[Trouble]:
        stations = [_as_station(folder) for folder in folders]
        away = [client for client, is_up in self._clients_up().items() if not is_up]
        found = []
        for client in away:
            keys = tuple(station.key for station in stations if station.client == client)
            if keys:
                found.append(Trouble(Kind.UNREACHABLE, keys, 0, scope="client", name=client))
        if recent is not None:
            for station in stations:
                if station.client in away:
                    continue  # Of course nothing comes from there.
                course = _course(recent, station.key)
                if trouble := trouble_of(station.key, course, recent.times, _NOW_STEP):
                    found.append(trouble)
        return joined(found, stations)

    def _before(self, seconds: int, now: float) -> StationCourses | None:
        """Return a longer view for what happened before the last hours. Its steps are long, so that it stays quick."""
        return self._stats.by_station(seconds, _LONG_STEP, now) if seconds > _NOW_SECONDS else None

    def _station(self, folder: Folder, shown: StationCourses | None, troubles: Sequence[Trouble]) -> dict[str, Any]:
        place = place_of(folder)
        kinds = [trouble.kind for trouble in troubles if folder.key in trouble.stations]
        nothing: list[int | None] = [0 if is_up else None for is_up in shown.was_up] if shown else []
        completed = shown.completed.get(folder.key, nothing) if shown else nothing
        failed = shown.failed.get(folder.key, nothing) if shown else nothing
        files = _total(completed), _total(failed)
        return {
            "key": folder.key,
            "name": place.name,
            "group": place.group,
            "path": f"{folder.client}:{folder.remote_path}" if folder.client else folder.path,
            "processor": folder.processor,
            "completed": completed,
            "failed": failed,
            "files": None if None in files else sum(count or 0 for count in files),
            "failures": files[1],
            "state": kinds[0] if kinds else "unknown" if None in files else "well" if any(files) else "idle",
        }


def _course(courses: StationCourses, key: str) -> Course:
    """Return what a station did. One that is not listed finished nothing, provided the pipeline reported."""
    nothing = [0 if is_up else None for is_up in courses.was_up]
    return Course(courses.completed.get(key, nothing), courses.failed.get(key, nothing))


def _as_station(folder: Folder) -> Station:
    return Station(folder.key, folder.processor, place_of(folder).group, folder.client)


def _total(counts: Sequence[int | None]) -> int | None:
    known = [count for count in counts if count is not None]
    return sum(known) if known else None


def _usually(recent: StationCourses | None) -> float | None:
    """Return how many files a minute usually has: the middle of all periods of ten minutes that were seen."""
    if recent is None or not recent.completed:
        return None
    rows = [*recent.completed.values(), *recent.failed.values()]
    steps = [sum(row[i] or 0 for row in rows) for i in range(len(recent.times))]
    wide = 600 // _NOW_STEP
    return median(sum(steps[i : i + wide]) for i in range(0, len(steps), wide)) / 10


def _finished(recent: StationCourses | None) -> int | None:
    """Return how many files were finished in the last ten minutes."""
    if recent is None:
        return None
    last = 600 // _NOW_STEP
    return sum(
        count or 0 for side in (recent.completed, recent.failed) for row in side.values() for count in row[-last:]
    )


def _happened(
    folders: Sequence[Folder], recent: StationCourses | None, before: StationCourses | None
) -> dict[str, list[Episode]]:
    """Return what was wrong with each station, and when."""
    if recent is None:
        return {}
    found = {}
    for folder in folders:
        own = episodes(_course(recent, folder.key), recent.times, _NOW_STEP)
        if before is not None:
            earlier = episodes(_course(before, folder.key), before.times, _LONG_STEP)
            own = linked(earlier, own, recent.times[0] - _NOW_STEP, 2 * _NOW_STEP)
        found[folder.key] = own
    return found


def _by_line(folders: Sequence[Folder], happened: dict[str, list[Episode]]) -> list[dict[str, Any]]:
    """Return the episodes of all stations with the line they belong to, in the order they began."""
    lines = {folder.key: place_of(folder).group or folder.key for folder in folders}
    found = [{"line": lines[key], "station": key, **asdict(one)} for key, own in happened.items() for one in own]
    return sorted(found, key=lambda one: float(one["since"]))


def _still(own: Sequence[Episode], begin: float, now: float) -> float:
    """Return for how many seconds of a period a station stood still although it usually works."""
    silent = (one for one in own if one.kind == Kind.SILENT)
    return sum(max(0.0, (one.until or now) - max(begin, one.since)) for one in silent)


def _failures(own: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Return why the newest files of a station failed, the most frequent reason first, and the newest of them."""
    reasons = Counter(file["error"] for file in own if file["error"])
    return {"reasons": reasons.most_common(_MOST_REASONS), "newest_failed": list(own[:_MOST_SHOWN])}


def _explained(
    troubles: Sequence[Trouble],
    folders: Sequence[Folder],
    failed: Sequence[dict[str, Any]],
    newest: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Add why files failed, and a file to look at: the newest that failed, or the last one that came."""
    places = {folder.key: place_of(folder) for folder in folders}
    answer = []
    for trouble in troubles:
        own = [file for file in failed if trouble.kind == Kind.FAILING and file["folder"] in trouble.stations]
        reasons = Counter(file["error"] for file in own if file["error"])
        only = trouble.stations[0]
        last = max(
            (newest[key] for key in trouble.stations if key in newest),
            key=lambda file: str(file["at"]),
            default=None,
        )
        answer.append(
            {
                **asdict(trouble),
                "since": trouble.since or None,
                "name": trouble.name or (places[only].name if trouble.scope == "station" else None),
                "group": places[only].group if trouble.scope == "station" else None,
                "reason": reasons.most_common(1)[0][0] if reasons else None,
                "file": own[0] if own else last,
            }
        )
    return answer
