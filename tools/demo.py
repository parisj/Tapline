"""Run the dashboard with made-up data, without Kafka, MinIO or Prometheus.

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
import random
import shutil
import tempfile
import threading
import time
from datetime import UTC, datetime
from functools import lru_cache, partial
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import cv2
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
from src.visualization.routes.integrity import INTEGRITY_KEY, IntegrityServices
from src.visualization.routes.metrics import init_blueprint as init_metrics_bp
from src.visualization.routes.pipeline import EXTENSION_KEY, PipelineServices
from src.visualization.server import serve
from src.visualization.services import ArtifactComputer
from src.visualization.services.pipeline_stats import PipelineStats
from src.visualization.services.prometheus_service import PrometheusQueryResult
from src.visualization.services.setup_service import SetupService
from src.visualization.services.status_service import ServiceCheck, ServiceState, StatusService
from src.visualization.viewers import get_default_viewer_registry

if TYPE_CHECKING:
    from collections.abc import Iterator

    from flask import Flask

    from src.storage.minio_service import MinioStorageService
    from src.storage.models import ObjectRef

STATES = ("data", "empty", "down")
PASSWORD = "tapline-demo"  # noqa: S105  it opens nothing but the demo
PROCESSORS = ("blob_detection", "edge_detection", "image_quality", "histogram_analysis", "contour_analysis")
_SECONDS_PER_FILE = dict(zip(PROCESSORS, (0.018, 0.043, 0.007, 0.061, 0.24), strict=True))
_MINUTE = 60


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
        keys = sorted(key for name, key in self._objects if name == bucket and key.startswith(prefix))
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


def _picture(rng: np.random.Generator, objects: int) -> bytes:
    """Draw dark round parts on a light ground, as a camera above a belt would see them."""
    image = np.full((240, 360, 3), 235, np.uint8)
    for _ in range(objects):
        center = (int(rng.integers(20, 340)), int(rng.integers(20, 220)))
        cv2.circle(image, center, int(rng.integers(5, 18)), (90, 80, 70), -1, cv2.LINE_AA)
    png: bytes = cv2.imencode(".png", image)[1].tobytes()
    return png


def _marked(png: bytes, processor: str) -> bytes:
    """Show in the picture what a processor found, as the overlay of a real one does."""
    image = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    if processor == "edge_detection":
        image = cv2.addWeighted(image, 0.35, np.full_like(image, 255), 0.65, 0)
        image[cv2.dilate(cv2.Canny(gray, 60, 160), np.ones((2, 2), np.uint8)) > 0] = (60, 60, 200)
    else:
        found, _ = cv2.findContours((gray < 160).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for outline in found:
            (x, y), radius = cv2.minEnclosingCircle(outline)
            cv2.circle(image, (round(x), round(y)), round(radius) + 4, (208, 120, 75), 2, cv2.LINE_AA)
    marked: bytes = cv2.imencode(".png", image)[1].tobytes()
    return marked


def _report(processor: str, objects: int, rng: np.random.Generator) -> dict[str, Any]:
    """Return what the processor would write about one file."""
    reports: dict[str, dict[str, Any]] = {
        "blob_detection": {"blob_count": objects, "avg_blob_size": round(float(rng.normal(22, 4)), 1), "passed": True},
        "edge_detection": {"edge_density": round(float(rng.beta(2, 9)), 3), "dominant_direction": "horizontal"},
        "image_quality": {
            "sharpness": round(float(rng.gamma(9, 14)), 1),
            "brightness": round(float(rng.normal(180, 12)), 1),
            "in_focus": True,
        },
        "histogram_analysis": {"mean_intensity": round(float(rng.normal(128, 9)), 1), "peaks": 2},
        "contour_analysis": {"contours": objects, "shape": str(rng.choice(["round", "oval", "open"]))},
    }
    return reports[processor]


def _put_file(storage: DemoStorage, data: bytes, mime: str, at: float, **labels: str) -> None:
    """Store a file under the hash of its content, as a worker does, so that its check is a real one."""
    storage.put("artifacts", hash_to_key(hashlib.sha256(data).hexdigest()), data, mime, at, **labels)


def _record(log: AuditLog, task_id: str, processor: str, at: float) -> None:
    """Add the events of a task to the history, as the recorder does."""
    for event_type in (EventType.TASK_CREATED, EventType.TASK_STARTED, EventType.TASK_COMPLETED):
        event = EventEnvelope.create(
            event_type, processor, {"task_id": task_id}, timestamp=datetime.fromtimestamp(at, UTC)
        )
        last = log.positions.get(0)
        log.add(0, last.offset + 1 if last else 0, event.to_json().encode())


def _fill(storage: DemoStorage, now: float) -> None:
    rng = np.random.default_rng(7)
    log = AuditLog.open(cast("MinioStorageService", storage))
    for i in reversed(range(60)):  # the oldest first, as they happened
        processor = PROCESSORS[i % len(PROCESSORS)]
        task_id = hashlib.sha256(f"demo {i}".encode()).hexdigest()  # as long as a real one
        at = now - 40 - i * 95
        labels = {"task_id": task_id, "processor_name": processor, "processor_version": "1.0.0"}
        objects = int(rng.integers(3, 19))
        source = _picture(rng, objects)
        _record(log, task_id, processor, at)
        report = {"file": f"frame_{i:04}.png", **_report(processor, objects, rng)}
        _put_file(storage, json.dumps(report).encode(), "application/json", at, name="report.json", **labels)
        if processor in {"blob_detection", "edge_detection"}:
            png = _marked(source, processor)
            _put_file(storage, png, "image/png", at, name="overlay.png", **labels)
    log.save()

    metrics: tuple[tuple[str, str, int, Any], ...] = (
        ("blob_detection", "blob_count", 3, lambda: int(rng.poisson(9))),
        ("blob_detection", "centroid", 96, lambda: {"x": rng.normal(180, 40), "y": rng.normal(120, 22)}),
        ("edge_detection", "edge_density", 3, lambda: float(rng.beta(2, 9))),
        ("image_quality", "sharpness", 3, lambda: float(rng.gamma(9, 14))),
        ("image_quality", "in_focus", 24, lambda: bool(rng.random() < 0.94)),
        ("contour_analysis", "shape", 8, lambda: str(rng.choice(["round", "oval", "open"], p=[0.6, 0.3, 0.1]))),
        ("histogram_analysis", "mean_intensity", 3, lambda: float(rng.normal(128, 9))),
    )
    for processor, name, mask, draw in metrics:
        for window in range(20):
            start = int(now) // _MINUTE * _MINUTE - (window + 1) * _MINUTE
            values = [draw() for _ in range(12)]
            numbers = [float(v) for v in values if isinstance(v, int | float)]
            # As the aggregation writes it: the sum of no numbers is 0.
            summary = {
                "count": len(values),
                "numeric_count": len(numbers),
                "sum": sum(numbers, 0.0),
                "min": min(numbers, default=None),
                "max": max(numbers, default=None),
            }
            document = {
                "processor_name": processor,
                "processor_version": "1.0.0",
                "metric_name": name,
                "aggregation_mask": mask,
                "window_start_unix": start,
                "window_end_unix": start + _MINUTE,
                "summary": summary,
                "values": values,
            }
            key = document_key(Metric.of(document), start, "demo")
            data = json.dumps(document).encode()
            storage.put("aggregates", key, data, "application/json", start, **metadata_of(document))


@lru_cache(maxsize=1)
def _prepared() -> Path:
    """Return a copy of the shipped settings, which the demo may change, with one user per role and a short history."""
    place = Path(tempfile.mkdtemp(prefix="tapline-demo-"))
    atexit.register(shutil.rmtree, place, ignore_errors=True)
    shutil.copytree(api_server.CONFIG_ROOT, place / "src/config", ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    shutil.copytree("src/algorithms", place / "src/algorithms", ignore=shutil.ignore_patterns("__pycache__"))  # to read
    rng = np.random.default_rng(3)
    for name in PROCESSORS:  # to try settings with
        folder = place / "input" / name
        folder.mkdir(parents=True)
        for i in range(6):
            (folder / f"frame_{i:04}.png").write_bytes(_picture(rng, int(rng.integers(3, 14))))
    access = open_access(place / "data/dashboard.db", place / "src/config", allow_clients=False)
    for role in Role:
        access.accounts.create(role.value, role, COMMAND_LINE, PASSWORD)
    editor = Caller("editor", Role.EDITOR)
    setting = ("algorithms/image_quality.toml", "thresholds.min_sharpness")
    access.editor.apply([Change(*setting, 100.0, 140.0)], editor, "Blurred images passed")
    access.editor.apply([Change(*setting, 140.0, 100.0)], editor, "Good images of dark parts were rejected")
    return place


def create_demo(state: str) -> Flask:
    """Wire the real application to made-up services."""
    storage: Any = DemoStorage(reachable=state != "down")
    if state == "data":
        _fill(storage, time.time())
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

    def answer(name: str, detail: str) -> tuple[ServiceState, str]:
        if state == "down" and name == "Pipeline":
            return ServiceState.UNKNOWN, "Prometheus does not answer"
        if state == "down":
            raise ConnectionError
        return ServiceState.UP, detail

    services = {
        "Pipeline": "Running",
        "Kafka": "1 broker, 4 topics",
        "MinIO": "4 buckets",
        "Prometheus": "Healthy",
    }
    checks = [
        ServiceCheck(name, partial(answer, name, detail), "http://localhost:9001" if name == "MinIO" else None)
        for name, detail in services.items()
    ]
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
    app = create_demo(args.state)
    print(f"The demo: http://{args.host}:{args.port}", flush=True)  # noqa: T201
    print(f"Sign in as viewer, editor or admin with the password {PASSWORD}", flush=True)  # noqa: T201
    serve(app, args.host, args.port)


if __name__ == "__main__":
    main()
