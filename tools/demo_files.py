"""The files of the demo: how many come, what is in them, what is measured, and how the history remembers them."""

from __future__ import annotations

import atexit
import hashlib
import json
import math
import random
import shutil
import tempfile
import zlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import numpy as np

from src.audit.log import AuditLog
from src.domain.events import EventEnvelope, EventType
from src.storage.metric_documents import Metric, by_folder, document_key, metadata_of
from src.storage.models import hash_to_key
from tools.demo_data import ENDINGS, Made, level_of, made
from tools.demo_facility import DATA_PROCESSORS, FACILITY, PROCESSORS, Watched
from tools.demo_pictures import VARIANTS, marked, picture

if TYPE_CHECKING:
    from src.storage.minio_service import MinioStorageService

NEWEST = hashlib.sha256(b"demo 0").hexdigest()  # the task of the newest file of the first processor, for links to it
SECONDS_PER_FILE = {
    **dict(zip(PROCESSORS, (0.018, 0.043, 0.007, 0.061, 0.24), strict=True)),
    **dict(zip(DATA_PROCESSORS, (0.004, 0.003, 0.002, 0.012), strict=True)),
}
_MINUTE = 60
_SHARP = 120  # below it a picture is out of focus
# What is recorded over time: the name, how it is aggregated, and its unit.
_METRICS: dict[str, tuple[tuple[str, int, str | None], ...]] = {
    "blob_detection": (("blob_count", 3, None), ("centroid", 96, None)),
    "edge_detection": (("edge_density", 3, None),),
    "image_quality": (("sharpness", 3, None), ("in_focus", 24, None)),
    "histogram_analysis": (("mean_intensity", 3, None),),
    "contour_analysis": (("shape", 8, None),),
    "vibration": (("vibration_level", 3, "mm/s"), ("main_frequency", 3, "Hz")),
    "table_check": (("missing_values", 3, "%"),),
    "log_scan": (("errors_per_1000", 3, None),),
    "sound_level": (("loudness", 3, "dB"), ("silence", 3, "%")),
}
_NAMES = {
    **dict(zip(PROCESSORS, ("washer", "seam", "label", "film", "seal"), strict=True)),
    **dict(zip(DATA_PROCESSORS, ("sensor", "export", "server", "call"), strict=True)),
}
_FAILURES = {
    "blob_detection": ("No part is on the table", "The picture is too dark: 12 of 255"),
    "edge_detection": ("No edge is stronger than the threshold 150", "The seam touches the border of the picture"),
    "image_quality": ("There is no label in the picture", "The file is not a complete picture"),
    "histogram_analysis": ("The lamp is off: every value is below 4", "The file is not a complete picture"),
    "contour_analysis": ("No closed outline was found", "The part lies outside of the picture"),
}
_SEEN = 6 * 3600  # what the curves show at first
_SEEDS = 4  # different files that measure about the same


def name_of(processor: str, number: int) -> str:
    """Return the name of a file."""
    return f"{_NAMES[processor]}_{number:04}.{ENDINGS.get(processor, 'jpg')}"


def sample(processor: str, variant: int) -> bytes:
    """Return a file to try settings with."""
    if processor in DATA_PROCESSORS:
        return made(processor, level_of(0.9 + variant / 25), variant, is_broken=False).content
    return picture(processor, variant)[0]


def _habit(processor: str, chance: random.Random, of_hour: int) -> int:
    """Return how many files a folder gets in a minute. Each one has a habit of its own."""
    return {
        "blob_detection": chance.choice((0, 1, 1, 2, 2, 3)),  # a camera that never stops
        "edge_detection": chance.choice((0, 0, 1, 1, 2)),
        "image_quality": chance.randint(6, 9) if of_hour % 15 < 2 else 0,  # a batch every quarter of an hour
        "histogram_analysis": chance.choice((2, 3, 4)) if of_hour < 25 else 0,  # half an hour of work
        "contour_analysis": chance.choice((0, 0, 0, 0, 0, 0, 1)),  # now and then
    }[processor]


@lru_cache(maxsize=200_000)
def files_in(folder: Watched, minute: int) -> tuple[int, int]:
    """Return how many files a folder completed and failed in a minute."""
    chance = random.Random(f"{folder.key} {minute}")  # nosec B311
    if folder.group:
        return FACILITY.files(folder, minute, chance)
    failed = chance.choice((1, 2)) if folder.processor == "edge_detection" and 38 <= minute % 60 < 41 else 0
    return _habit(folder.processor, chance, minute % 60), failed


def _wave(at: float, minutes: float, shift: float = 0) -> float:
    """Return a slow change between -1 and 1, because nothing in a real process jumps from file to file."""
    return math.sin(2 * math.pi * at / (minutes * _MINUTE) + shift)


def _wear(at: float) -> float:
    """Return how far the seam has drifted: it grows until files fail, and then somebody corrects it."""
    of_hour = at / _MINUTE % 60
    return max(0.0, 1 - abs(of_hour - 37) / 14) if of_hour <= 41 else 0.0


def _report(processor: str, objects: int, at: float, rng: np.random.Generator, wear: float) -> dict[str, Any]:
    """Return what the processor would write about a picture."""
    sharpness = round(148 + 22 * _wave(at, 190) + float(rng.normal(0, 13)), 1)
    reports: dict[str, dict[str, Any]] = {
        "blob_detection": {
            "blob_count": objects,
            "avg_blob_size": round(22 + 2 * _wave(at, 75) + float(rng.normal(0, 1)), 1),
        },
        "edge_detection": {
            "edge_density": round(0.16 + 0.02 * _wave(at, 50) + 0.17 * wear + float(rng.normal(0, 0.012)), 3),
            "dominant_direction": "horizontal",
        },
        "image_quality": {
            "sharpness": sharpness,
            "brightness": round(float(rng.normal(180, 6)), 1),
            "in_focus": sharpness > _SHARP,
        },
        "histogram_analysis": {
            "mean_intensity": round(126 + 9 * _wave(at, 100, 2) + float(rng.normal(0, 2)), 1),
            "peaks": 2,
        },
        "contour_analysis": {
            "contours": objects,
            "shape": str(rng.choice(["round", "oval", "open"], p=[0.6, 0.3, 0.1])),
        },
    }
    return reports[processor]


def _put_file(storage: Any, data: bytes, mime: str, at: float, **labels: str) -> dict[str, Any]:  # noqa: ANN401
    """Store a file under the hash of its content, as a worker does, so that its check is a real one."""
    key = hash_to_key(hashlib.sha256(data).hexdigest())
    storage.put("artifacts", key, data, mime, at, **labels)
    return {"bucket": "artifacts", "key": key, "size": len(data), "mime": mime}


@lru_cache(maxsize=2)
def places(watched: tuple[Watched, ...]) -> dict[str, Path]:
    """Return the watched folders. The pictures in them are links to those that are there once."""
    root = Path(tempfile.mkdtemp(prefix="tapline-demo-files-"))
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    each = [(name, variant) for name in PROCESSORS for variant in range(VARIANTS)]
    with ThreadPoolExecutor() as pool:  # OpenCV draws without holding the interpreter.
        for (name, variant), (content, _) in zip(each, pool.map(lambda one: picture(*one), each), strict=True):
            (root / f".{name}{variant}.jpg").write_bytes(content)
    folders = {one.key: root / one.path for one in watched}
    for folder in folders.values():
        folder.mkdir(parents=True)
    return folders


@dataclass(frozen=True)
class _DemoFile:
    folder: Watched
    path: Path
    variant: int
    at: float
    failed: bool
    task_id: str

    @property
    def processor(self) -> str:
        return self.folder.processor

    @property
    def is_picture(self) -> bool:
        return self.processor not in DATA_PROCESSORS

    @property
    def made(self) -> Made:
        """Return what is in it, for files that are no pictures."""
        slow = 0.02 * _wave(self.at, 170, len(self.processor)) + 0.01 * (self.variant % 5 - 2)
        factor = FACILITY.shift(self.folder, int(self.at) // _MINUTE) + slow
        return made(self.processor, level_of(factor), self.variant % _SEEDS, is_broken=self.failed)

    @property
    def content(self) -> bytes:
        return picture(self.processor, self.variant)[0] if self.is_picture else self.made.content

    @property
    def error(self) -> str | None:
        if not self.failed:
            return None
        return _FAILURES[self.processor][self.variant % 4 == 0] if self.is_picture else self.made.error


def _variant(processor: str, minute: int, chance: int) -> int:
    """Return which picture a file is. How many parts lie on the table changes slowly, everything else by chance."""
    if processor != "blob_detection":
        return chance % VARIANTS
    return round((VARIANTS - 1) * (0.5 + 0.36 * _wave(minute * _MINUTE, 42))) + chance % 3 - 1


def _files_since(watched: tuple[Watched, ...], start: float, now: float) -> list[_DemoFile]:
    """Return the files DemoPrometheus counts, in the order they came."""
    found = []
    folders = places(watched)
    for minute in range(int(start) // _MINUTE, int(now) // _MINUTE):
        for folder in watched:
            completed, failed = files_in(folder, minute)
            for i in range(completed + failed):
                ending = ENDINGS.get(folder.processor, "jpg")
                name = f"{_NAMES[folder.processor]}_{minute % 100_000:05}{i}.{ending}"
                variant = _variant(folder.processor, minute, zlib.crc32(f"{folder.group}{name}".encode()))
                # At the end of the minute, because a bar covers what lies before its time.
                at = (minute + 1) * _MINUTE - (i + 1) / 100
                task_id = hashlib.sha256(f"{folder.key}/{name}".encode()).hexdigest()  # as long as a real one
                found.append(_DemoFile(folder, folders[folder.key] / name, variant, at, i < failed, task_id))
    return sorted(found, key=lambda file: file.at)


def _write(file: _DemoFile, watched: tuple[Watched, ...]) -> None:
    if file.path.exists():
        return
    if file.is_picture:
        root = places(watched)[file.folder.key].parents[file.folder.path.count("/")]
        file.path.hardlink_to(root / f".{file.processor}{file.variant}.jpg")
    else:
        file.path.write_bytes(file.content)


def _record(log: AuditLog, file: _DemoFile, artifacts: list[dict[str, Any]]) -> None:
    """Add the events of a file to the history, as the recorder does."""
    who = {"task_id": file.task_id, "processor_name": file.processor, "processor_version": "1.0.0"}
    came = {
        "task_id": file.task_id,
        "directory_key": file.folder.key,
        "path": str(file.path),
        "fingerprint": "demo",
        "file_hash": _hash_of(file.content),
    }
    seconds = SECONDS_PER_FILE[file.processor] * (0.8 + file.variant / 20)
    events: list[tuple[EventType, dict[str, Any]]] = [
        (EventType.TASK_CREATED, came),
        (EventType.TASK_STARTED, who),
        *((EventType.ARTIFACT_STORED, {"source_task_id": file.task_id, **artifact}) for artifact in artifacts),
        (EventType.TASK_FAILED, {**who, "error": file.error, "error_type": "ProcessingError"})
        if file.failed
        else (EventType.TASK_COMPLETED, {**who, "duration_ms": seconds * 1000}),
    ]
    for event_type, payload in events:
        event = EventEnvelope.create(
            event_type, file.folder.key, payload, timestamp=datetime.fromtimestamp(file.at, UTC)
        )
        last = log.positions.get(0)
        log.add(0, last.offset + 1 if last else 0, event.to_json().encode())


@lru_cache(maxsize=4000)
def _hash_of(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


class DemoFiles:
    """Lets files come in: those of the past at once, and then those of every minute that has passed."""

    def __init__(self, storage: Any, watched: tuple[Watched, ...], start: float, known: float) -> None:  # noqa: ANN401
        """Single files are there from ``known`` on. Before that there is only what was measured."""
        self._storage = storage
        self._watched = watched
        self._known = known
        self._rng = np.random.default_rng(7)
        self._log = AuditLog.open(cast("MinioStorageService", storage))
        self._until = start
        self._is_first = True

    def catch_up(self, now: float) -> None:
        """Process what came until the last full minute."""
        files = _files_since(self._watched, self._until, now)
        if self._is_first:
            newest = max(i for i, file in enumerate(files) if file.processor == PROCESSORS[0] and not file.failed)
            files[newest] = replace(files[newest], task_id=NEWEST)
        self._until, self._is_first = now, False
        # Values and where they came from, by processor, metric, kind, unit and minute
        measured: dict[tuple[str, str, int, str | None, int], list[tuple[Any, str]]] = defaultdict(list)
        for file in files:
            values = self._process(file)
            for name, mask, unit in _METRICS[file.processor] if values else ():
                if name in values:
                    minute = int(file.at) // _MINUTE
                    measured[file.processor, name, mask, unit, minute].append((values[name], file.folder.key))
        if files:
            self._log.save()
        for (processor, name, mask, unit, minute), found in measured.items():
            _put_window(self._storage, Metric(processor, "1.0.0", name), mask, unit, minute * _MINUTE, found)

    def _process(self, file: _DemoFile) -> dict[str, Any]:
        """Store what a worker would write about a file. Return what was measured."""
        is_known = file.at >= self._known
        if file.at < self._until - _SEEN and int(file.task_id[:2], 16) % 4:
            return {}  # A quarter of the older files is enough to know what is usual.
        if is_known:
            _write(file, self._watched)
        if file.failed:
            if is_known:
                _record(self._log, file, [])
            return {}
        values, report = self._measure(file)
        if is_known:
            labels = {"task_id": file.task_id, "processor_name": file.processor, "processor_version": "1.0.0"}
            stored = [_put_file(self._storage, report, "application/json", file.at, name="report.json", **labels)]
            if file.processor in {"blob_detection", "edge_detection", "contour_analysis"}:
                png = marked(file.processor, file.variant)
                stored.append(_put_file(self._storage, png, "image/png", file.at, name="overlay.png", **labels))
            _record(self._log, file, stored)
        return values

    def _measure(self, file: _DemoFile) -> tuple[dict[str, Any], bytes]:
        if not file.is_picture:
            return file.made.values, file.made.report
        wear = 0.0 if file.folder.group else _wear(file.at)
        found = _report(file.processor, picture(file.processor, file.variant)[1], file.at, self._rng, wear)
        if file.folder.group:
            found = FACILITY.measured_at(file.folder, int(file.at) // _MINUTE, found)
        places_of_parts = {"centroid": {"x": self._rng.normal(180, 40), "y": self._rng.normal(120, 22)}}
        return {**found, **places_of_parts}, json.dumps(found).encode()


def _put_window(
    storage: Any,  # noqa: ANN401
    metric: Metric,
    mask: int,
    unit: str | None,
    start: int,
    measured: list[tuple[Any, str]],
) -> None:
    """Store what was measured in a minute as the aggregation writes it. The sum of no numbers is 0."""
    values = [value for value, _ in measured]
    numbers = [float(value) for value in values if isinstance(value, int | float)]
    document = {
        "processor_name": metric.processor,
        "processor_version": metric.version,
        "metric_name": metric.name,
        "aggregation_mask": mask,
        "meta": {"unit": unit} if unit else {},
        "window_start_unix": start,
        "window_end_unix": start + _MINUTE,
        "summary": {
            "count": len(values),
            "numeric_count": len(numbers),
            "sum": sum(numbers, 0.0),
            "min": min(numbers, default=None),
            "max": max(numbers, default=None),
        },
        "values": values,
        "folders": by_folder(values, [folder for _, folder in measured]),
    }
    key = document_key(metric, start, "demo")
    storage.put("aggregates", key, json.dumps(document).encode(), "application/json", start, **metadata_of(document))
