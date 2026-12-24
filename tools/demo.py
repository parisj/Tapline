"""Run the dashboard with made-up data, without Kafka, a storage or Prometheus.

pixi run demo                    a pipeline with results
pixi run demo --state empty      a new installation
pixi run demo --state down       every service unreachable
pixi run demo --host 192.0.2.7   reachable for other devices at this address of the machine
"""

from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import math
import random
import shutil
import tempfile
import threading
import time
import zlib
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import lru_cache, partial
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import numpy as np

from src.access.accounts import COMMAND_LINE, Caller, Role
from src.audit.check import LogCheck
from src.audit.files import FileCheck
from src.audit.log import AuditLog
from src.config.loader import load_runtime_config
from src.dispatch.routes import load_routes_toml
from src.domain.events import EventEnvelope, EventType
from src.setup.edit import Change
from src.setup.review import fingerprint
from src.storage.metric_documents import Metric, document_key, metadata_of
from src.storage.minio_service import ConflictError
from src.storage.models import hash_to_key
from src.visualization import api_server
from src.visualization.discovery import DiscoveryService
from src.visualization.reading import SIGN_IN_KEY
from src.visualization.routes.access import ACCESS_KEY, open_access
from src.visualization.routes.artifacts import init_blueprint as init_artifacts_bp
from src.visualization.routes.audit import init_blueprint as init_audit_bp
from src.visualization.routes.files import FILES_KEY, ORIGINALS_KEY
from src.visualization.routes.integrity import INTEGRITY_KEY, IntegrityServices
from src.visualization.routes.metrics import init_blueprint as init_metrics_bp
from src.visualization.routes.pipeline import EXTENSION_KEY, PipelineServices
from src.visualization.server import serve
from src.visualization.services import ArtifactComputer
from src.visualization.services.file_history import FileHistory
from src.visualization.services.originals import Originals
from src.visualization.services.pipeline_stats import PipelineStats
from src.visualization.services.prometheus_service import PrometheusQueryResult
from src.visualization.services.setup_service import SetupService
from src.visualization.services.status_service import ServiceCheck, ServiceState, StatusService
from src.visualization.viewers import get_default_viewer_registry
from tools.demo_pictures import VARIANTS, marked, picture

if TYPE_CHECKING:
    from collections.abc import Iterator

    from flask import Flask

    from src.storage.minio_service import MinioStorageService
    from src.storage.models import ObjectRef

STATES = ("data", "empty", "down")
PASSWORD = "tapline-demo"  # noqa: S105  it opens nothing but the demo
PROCESSORS = ("blob_detection", "edge_detection", "image_quality", "histogram_analysis", "contour_analysis")
_SECONDS_PER_FILE = dict(zip(PROCESSORS, (0.018, 0.043, 0.007, 0.061, 0.24), strict=True))
NEWEST = hashlib.sha256(b"demo 0").hexdigest()  # the task of the newest file of the first processor, for links to it
COMING_KEY = "demo_files"  # where the application keeps the files that are still to come
_MINUTE = 60
_SHARP = 120  # below it a picture is out of focus
# What is recorded over time: the name, how it is aggregated, and whether it is in the report.
_METRICS = {
    "blob_detection": (("blob_count", 3), ("centroid", 96)),
    "edge_detection": (("edge_density", 3),),
    "image_quality": (("sharpness", 3), ("in_focus", 24)),
    "histogram_analysis": (("mean_intensity", 3),),
    "contour_analysis": (("shape", 8),),
}
_NAMES = dict(zip(PROCESSORS, ("washer", "seam", "label", "film", "seal"), strict=True))
_FAILURES = ("No edge is stronger than the threshold 150", "The seam touches the border of the picture")


def _etag(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class DemoStorage:
    """Keeps objects in memory and answers like MinioStorageService."""

    def __init__(self, *, reachable: bool) -> None:
        self.buckets = {name: name for name in ("artifacts", "inputs", "aggregates", "metric-values", "audit")}
        self._reachable = reachable
        self._objects: dict[tuple[str, str], SimpleNamespace] = {}
        self._client = SimpleNamespace(stat_object=self._stat)
        self._writing = threading.Lock()

    def put(self, bucket: str, key: str, data: bytes, mime: str, at: float, **metadata: str) -> None:
        self._objects[bucket, key] = SimpleNamespace(
            data=data,
            content_type=mime,
            size=len(data),
            last_modified=datetime.fromtimestamp(at, UTC),
            metadata={f"x-amz-meta-{name}": value for name, value in metadata.items()},
        )

    def _stat(self, bucket: str, key: str) -> SimpleNamespace:
        self._check()
        return self._objects[bucket, key]

    def _check(self) -> None:
        if not self._reachable:
            raise ConnectionError

    def list_objects(self, bucket: str, prefix: str = "", limit: int = 1000) -> list[dict[str, Any]]:
        return list(self.iter_objects(bucket, prefix, limit))

    def iter_objects(
        self,
        bucket: str,
        prefix: str = "",
        limit: int | None = None,
        *,
        start_after: str | None = None,
        with_metadata: bool = False,
    ) -> Iterator[dict[str, Any]]:
        self._check()
        keys = sorted(key for name, key in list(self._objects) if name == bucket and key.startswith(prefix))
        for key in [key for key in keys if key > (start_after or "")][:limit]:
            item = self._objects[bucket, key]
            found = {"key": key, "size": item.size, "last_modified": item.last_modified, "etag": _etag(item.data)}
            yield (
                {**found, "metadata": {**item.metadata, "content-type": item.content_type}} if with_metadata else found
            )

    def list_folders(self, bucket: str, prefix: str = "") -> list[str]:
        below = [obj["key"][len(prefix) :] for obj in self.iter_objects(bucket, prefix)]
        return sorted({key.split("/")[0] for key in below if "/" in key})

    def retrieve_with_etag(self, bucket: str, key: str) -> tuple[bytes, str]:
        self._check()
        if (bucket, key) not in self._objects:
            raise FileNotFoundError(key)
        data: bytes = self._objects[bucket, key].data
        return data, _etag(data)

    def store_if_unchanged(self, data: bytes, bucket: str, key: str, *, etag: str | None) -> str:
        self._check()
        with self._writing:
            found = self._objects.get((bucket, key))
            if (_etag(found.data) if found else None) != etag:
                raise ConflictError(key)
            self.put(bucket, key, data, "application/json", time.time())
        return _etag(data)

    def retrieve_by_key(self, bucket: str, key: str) -> bytes:
        self._check()
        data: bytes = self._objects[bucket, key].data
        return data

    def get_object_info(self, ref: ObjectRef) -> dict[str, Any] | None:
        item = self._objects.get((ref.bucket, ref.key))
        return {"content_type": item.content_type, "metadata": item.metadata} if item else None

    def retrieve_piece(self, bucket: str, key: str, offset: int, length: int) -> tuple[bytes, str]:
        data, etag = self.retrieve_with_etag(bucket, key)
        return data[offset : offset + length], etag


@lru_cache(maxsize=20_000)
def _files(name: str, minute: int) -> tuple[int, int]:
    """How many files a processor completed and failed in a minute. Each folder has a habit of its own."""
    chance = random.Random(f"{name} {minute}")  # nosec B311
    of_hour = minute % 60
    completed = {
        "blob_detection": chance.choice((0, 1, 1, 2, 2, 3)),  # a camera that never stops
        "edge_detection": chance.choice((0, 0, 1, 1, 2)),
        "image_quality": chance.randint(6, 9) if of_hour % 15 < 2 else 0,  # a batch every quarter of an hour
        "histogram_analysis": chance.choice((2, 3, 4)) if of_hour < 25 else 0,  # half an hour of work
        "contour_analysis": chance.choice((0, 0, 0, 0, 0, 0, 1)),  # now and then
    }[name]
    failed = chance.choice((1, 2)) if name == "edge_detection" and 38 <= of_hour < 41 else 0
    return completed, failed


class DemoPrometheus:
    """Answers the queries of PipelineStats from the habits of the demo folders."""

    def __init__(self, state: str, running: str) -> None:
        self._state = state
        self._running = running

    def query(self, promql: str) -> PrometheusQueryResult:
        if promql.startswith("(max("):
            return self._answer([{"metric": {}, "value": [0, "1"]}])
        if promql == "tapline_config_info":
            return self._answer([{"metric": {"fingerprint": self._running}, "value": [0, "1"]}])
        window = int(promql.rsplit("[", 1)[1].split("s]")[0])
        now = int(time.time())
        amounts = {name: self._amount(promql, name, now - window, now) for name in PROCESSORS}
        if "by (processor_name)" in promql:
            rows = [{"metric": {"processor_name": name}, "value": [0, str(value)]} for name, value in amounts.items()]
        else:
            rows = [{"metric": {}, "value": [0, str(sum(amounts.values()))]}]
        return self._answer(rows)

    def query_range(self, promql: str, start: str, end: str, step: str = "60") -> PrometheusQueryResult:
        width = int(step)
        times = range(int(start), int(end) + 1, width)

        def values(names: tuple[str, ...]) -> list[list[Any]]:
            return [[at, str(sum(self._amount(promql, name, at - width, at) for name in names))] for at in times]

        if "by (processor_name)" in promql:
            return self._answer(
                [{"metric": {"processor_name": name}, "values": values((name,))} for name in PROCESSORS]
            )
        return self._answer([{"metric": {}, "values": values(PROCESSORS)}])

    @staticmethod
    def _amount(promql: str, name: str, start: int, end: int) -> float:
        done = [_files(name, minute) for minute in range(start // _MINUTE, end // _MINUTE)]
        completed, failed = (sum(column) for column in zip(*done, strict=True)) if done else (0, 0)
        if "failed" in promql:
            return failed
        if "seconds_sum" in promql:
            return completed * _SECONDS_PER_FILE[name]
        return completed

    def _answer(self, rows: list[dict[str, Any]]) -> PrometheusQueryResult:
        if self._state == "down":
            return PrometheusQueryResult(success=False, data={"status": "error", "data": {"result": []}})
        result = [] if self._state == "empty" else rows
        return PrometheusQueryResult(success=True, data={"status": "success", "data": {"result": result}})


def _wave(at: float, minutes: float, shift: float = 0) -> float:
    """Return a slow change between -1 and 1, because nothing in a real process jumps from file to file."""
    return math.sin(2 * math.pi * at / (minutes * _MINUTE) + shift)


def _wear(at: float) -> float:
    """Return how far the seam has drifted: it grows until files fail, and then somebody corrects it."""
    of_hour = at / _MINUTE % 60
    return max(0.0, 1 - abs(of_hour - 37) / 14) if of_hour <= 41 else 0.0


def _report(processor: str, objects: int, at: float, rng: np.random.Generator) -> dict[str, Any]:
    """Return what the processor would write about one file."""
    sharpness = round(148 + 22 * _wave(at, 190) + float(rng.normal(0, 13)), 1)
    reports: dict[str, dict[str, Any]] = {
        "blob_detection": {
            "blob_count": objects,
            "avg_blob_size": round(22 + 2 * _wave(at, 75) + float(rng.normal(0, 1)), 1),
        },
        "edge_detection": {
            "edge_density": round(0.16 + 0.02 * _wave(at, 50) + 0.17 * _wear(at) + float(rng.normal(0, 0.012)), 3),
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


def _put_file(storage: DemoStorage, data: bytes, mime: str, at: float, **labels: str) -> dict[str, Any]:
    """Store a file under the hash of its content, as a worker does, so that its check is a real one."""
    key = hash_to_key(hashlib.sha256(data).hexdigest())
    storage.put("artifacts", key, data, mime, at, **labels)
    return {"bucket": "artifacts", "key": key, "size": len(data), "mime": mime}


@lru_cache(maxsize=1)
def _folders() -> dict[str, Path]:
    """Return the watched folders with every picture there is once. The files of the demo are links to these."""
    place = Path(tempfile.mkdtemp(prefix="tapline-demo-files-"))
    atexit.register(shutil.rmtree, place, ignore_errors=True)
    folders = {name: place / name for name in PROCESSORS}
    for name, folder in folders.items():
        folder.mkdir()
        for variant in range(VARIANTS):
            (folder / f".{variant}.jpg").write_bytes(picture(name, variant)[0])
    return folders


@dataclass(frozen=True)
class _DemoFile:
    processor: str
    path: Path
    variant: int
    at: float
    failed: bool
    task_id: str


def _variant(processor: str, minute: int, chance: int) -> int:
    """Return which picture a file is. How many parts lie on the table changes slowly, everything else by chance."""
    if processor != "blob_detection":
        return chance % VARIANTS
    return round((VARIANTS - 1) * (0.5 + 0.36 * _wave(minute * _MINUTE, 42))) + chance % 3 - 1


def _files_since(start: float, now: float) -> list[_DemoFile]:
    """Return the files DemoPrometheus counts, in the order they came."""
    found = []
    for minute in range(int(start) // _MINUTE, int(now) // _MINUTE):
        for processor in PROCESSORS:
            completed, failed = _files(processor, minute)
            for i in range(completed + failed):
                name = f"{_NAMES[processor]}_{minute % 100_000:05}{i}.jpg"
                variant = _variant(processor, minute, zlib.crc32(name.encode()))
                path = _folders()[processor] / name
                if not path.exists():
                    path.hardlink_to(path.with_name(f".{variant}.jpg"))
                # At the end of the minute, because a bar covers what lies before its time.
                at = (minute + 1) * _MINUTE - (i + 1) / 100
                task_id = hashlib.sha256(name.encode()).hexdigest()  # as long as a real one
                found.append(_DemoFile(processor, path, variant, at, i < failed, task_id))
    return sorted(found, key=lambda file: file.at)


def _record(log: AuditLog, file: _DemoFile, artifacts: list[dict[str, Any]]) -> None:
    """Add the events of a file to the history, as the recorder does."""
    who = {"task_id": file.task_id, "processor_name": file.processor, "processor_version": "1.0.0"}
    came = {
        "task_id": file.task_id,
        "directory_key": file.processor,
        "path": str(file.path),
        "fingerprint": "demo",
        "file_hash": _hash_of(file.processor, file.variant),
    }
    seconds = _SECONDS_PER_FILE[file.processor] * (0.8 + file.variant / 20)
    events: list[tuple[EventType, dict[str, Any]]] = [
        (EventType.TASK_CREATED, came),
        (EventType.TASK_STARTED, who),
        *((EventType.ARTIFACT_STORED, {"source_task_id": file.task_id, **artifact}) for artifact in artifacts),
        (EventType.TASK_FAILED, {**who, "error": _FAILURES[file.variant % 2], "error_type": "ProcessingError"})
        if file.failed
        else (EventType.TASK_COMPLETED, {**who, "duration_ms": seconds * 1000}),
    ]
    for event_type, payload in events:
        event = EventEnvelope.create(
            event_type, file.processor, payload, timestamp=datetime.fromtimestamp(file.at, UTC)
        )
        last = log.positions.get(0)
        log.add(0, last.offset + 1 if last else 0, event.to_json().encode())


@lru_cache(maxsize=len(PROCESSORS) * VARIANTS)
def _hash_of(processor: str, variant: int) -> str:
    return hashlib.sha256(picture(processor, variant)[0]).hexdigest()


class DemoFiles:
    """Lets files come in: those of the past at once, and then those of every minute that has passed."""

    def __init__(self, storage: DemoStorage, start: float) -> None:
        self._storage = storage
        self._rng = np.random.default_rng(7)
        self._log = AuditLog.open(cast("MinioStorageService", storage))
        self._until = start
        self._is_first = True

    def catch_up(self, now: float) -> None:
        """Process what came until the last full minute."""
        files = _files_since(self._until, now)
        if self._is_first:
            newest = max(i for i, file in enumerate(files) if file.processor == PROCESSORS[0])
            files[newest] = replace(files[newest], task_id=NEWEST)
        self._until, self._is_first = now, False
        measured: dict[tuple[str, str, int, int], list[Any]] = defaultdict(list)  # by processor, metric, kind, minute
        for file in files:
            for name, mask, value in self._process(file):
                measured[file.processor, name, mask, int(file.at) // _MINUTE].append(value)
        if files:
            self._log.save()
        for (processor, name, mask, minute), values in measured.items():
            _put_window(self._storage, Metric(processor, "1.0.0", name), mask, minute * _MINUTE, values)

    def _process(self, file: _DemoFile) -> list[tuple[str, int, Any]]:
        """Store what a worker would write about a file. Return what was measured: name, kind and value."""
        if file.failed:
            _record(self._log, file, [])
            return []
        rng = self._rng
        labels = {"task_id": file.task_id, "processor_name": file.processor, "processor_version": "1.0.0"}
        report = _report(file.processor, picture(file.processor, file.variant)[1], file.at, rng)
        content = json.dumps(report).encode()
        stored = [_put_file(self._storage, content, "application/json", file.at, name="report.json", **labels)]
        if file.processor in {"blob_detection", "edge_detection", "contour_analysis"}:
            png = marked(file.processor, file.variant)
            stored.append(_put_file(self._storage, png, "image/png", file.at, name="overlay.png", **labels))
        _record(self._log, file, stored)
        places = {"centroid": {"x": rng.normal(180, 40), "y": rng.normal(120, 22)}}
        return [(name, mask, {**report, **places}[name]) for name, mask in _METRICS[file.processor]]


def _keep_going(files: DemoFiles) -> None:
    """Let files come in for as long as the demo runs."""
    while True:
        time.sleep(_MINUTE - time.time() % _MINUTE + 0.1)
        files.catch_up(time.time())


def _put_window(storage: DemoStorage, metric: Metric, mask: int, start: int, values: list[Any]) -> None:
    """Store what was measured in a minute as the aggregation writes it. The sum of no numbers is 0."""
    numbers = [float(value) for value in values if isinstance(value, int | float)]
    document = {
        "processor_name": metric.processor,
        "processor_version": metric.version,
        "metric_name": metric.name,
        "aggregation_mask": mask,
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
    }
    key = document_key(metric, start, "demo")
    storage.put("aggregates", key, json.dumps(document).encode(), "application/json", start, **metadata_of(document))


@lru_cache(maxsize=1)
def _prepared() -> Path:
    """Return a copy of the shipped settings, which the demo may change, with one user per role and a short history."""
    place = Path(tempfile.mkdtemp(prefix="tapline-demo-"))
    atexit.register(shutil.rmtree, place, ignore_errors=True)
    shutil.copytree(api_server.CONFIG_ROOT, place / "src/config", ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    shutil.copytree("src/algorithms", place / "src/algorithms", ignore=shutil.ignore_patterns("__pycache__"))  # to read
    for name in PROCESSORS:  # to try settings with
        folder = place / "input" / name
        folder.mkdir(parents=True)
        for variant in range(6):
            (folder / f"{_NAMES[name]}_{variant:04}.jpg").write_bytes(picture(name, variant)[0])
    access = open_access(place / "data/dashboard.db", place / "src/config", allow_clients=False)
    for role in Role:
        access.accounts.create(role.value, role, COMMAND_LINE, PASSWORD)
    editor = Caller("editor", Role.EDITOR)
    setting = ("algorithms/image_quality.toml", "thresholds.min_sharpness")
    access.editor.apply([Change(*setting, 100.0, 140.0)], editor, "Blurred images passed")
    access.editor.apply([Change(*setting, 140.0, 100.0)], editor, "Good images of dark parts were rejected")
    return place


def create_demo(state: str, seconds: int = 4000) -> Flask:
    """Wire the real application to made-up services. There are single files for this many seconds."""
    storage: Any = DemoStorage(reachable=state != "down")
    api_server.app.extensions.pop(COMING_KEY, None)
    if state == "data":
        files = DemoFiles(storage, time.time() - seconds)
        files.catch_up(time.time())
        api_server.app.extensions[COMING_KEY] = files
    place = Path(tempfile.mkdtemp(prefix="tapline-demo-"))
    atexit.register(shutil.rmtree, place, ignore_errors=True)
    shutil.copytree(_prepared(), place, dirs_exist_ok=True)
    config = place / "src/config"
    runtime = load_runtime_config(config / "pipeline.toml")
    routes = load_routes_toml(config / "routes.toml", config_root=config)
    discovery = DiscoveryService(runtime, routes, storage)
    init_metrics_bp(storage, discovery, ArtifactComputer())
    init_artifacts_bp(storage, discovery, get_default_viewer_registry())
    integrity = IntegrityServices(LogCheck(storage), FileCheck(storage))
    init_audit_bp(storage, check=integrity.events)  # Prometheus is not asked: the demo has no Kafka.
    api_server.app.extensions[INTEGRITY_KEY] = integrity
    history = FileHistory(storage, {key: route.algorithm for key, route in routes.items()})
    api_server.app.extensions[FILES_KEY] = history
    api_server.app.extensions[ORIGINALS_KEY] = Originals(history, _folders())

    def answer(name: str, detail: str) -> tuple[ServiceState, str]:
        if state == "down" and name == "Pipeline":
            return ServiceState.UNKNOWN, "Prometheus does not answer"
        if state == "down":
            raise ConnectionError
        return ServiceState.UP, detail

    services = {
        "Pipeline": "Running",
        "Kafka": "1 broker, 4 topics",
        "Storage": "5 buckets",
        "Prometheus": "Healthy",
    }
    checks = [ServiceCheck(name, partial(answer, name, detail), None) for name, detail in services.items()]
    prometheus: Any = DemoPrometheus(state, fingerprint(config))
    api_server.app.extensions[ACCESS_KEY] = open_access(place / "data/dashboard.db", config, allow_clients=False)
    api_server.app.extensions[SIGN_IN_KEY] = False  # On purpose, for every address: there is nothing real to see.
    api_server.app.extensions[EXTENSION_KEY] = PipelineServices(
        stats=PipelineStats(prometheus),
        status=StatusService(checks),
        setup=SetupService(config, prometheus),
    )
    return api_server.app


def main(argv: list[str] | None = None) -> None:
    """Serve the demo, on the local machine unless told otherwise."""
    parser = argparse.ArgumentParser(description="Run the dashboard with made-up data.")
    parser.add_argument("--state", choices=STATES, default="data")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on, for example to open it on a phone")
    parser.add_argument("--port", type=int, default=api_server.PORT)
    args = parser.parse_args(argv)
    app = create_demo(args.state, seconds=24 * 3600)
    if COMING_KEY in app.extensions:
        threading.Thread(target=_keep_going, args=(app.extensions[COMING_KEY],), daemon=True).start()
    print(f"The demo: http://{args.host}:{args.port}", flush=True)  # noqa: T201
    print(f"Sign in as viewer, editor or admin with the password {PASSWORD}", flush=True)  # noqa: T201
    serve(app, args.host, args.port)


if __name__ == "__main__":
    main()
