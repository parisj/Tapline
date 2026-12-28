"""Run the dashboard with made-up data, without Kafka, a storage or Prometheus.

pixi run demo                    48 folders with pictures, tables, logs, vibration and sound
pixi run demo --large            more than a thousand folders at 24 places, which takes a minute to begin
pixi run demo --small            five folders with pictures
pixi run demo --state empty      a new installation
pixi run demo --state down       every service unreachable
pixi run demo --host 192.0.2.7   reachable for other devices at this address of the machine
"""

from __future__ import annotations

import argparse
import atexit
import base64
import hashlib
import shutil
import tempfile
import threading
import time
from datetime import UTC, datetime
from functools import lru_cache, partial
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from src.access.accounts import COMMAND_LINE, Caller, Role
from src.audit.check import LogCheck
from src.audit.files import FileCheck
from src.config.loader import load_runtime_config
from src.dispatch.routes import load_routes_toml
from src.setup.edit import Change
from src.setup.review import fingerprint
from src.storage.minio_service import ConflictError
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
from src.visualization.services.signals import SignalService
from src.visualization.services.status_service import ServiceCheck, ServiceState, StatusService
from src.visualization.viewers import get_default_viewer_registry
from tools.demo_facility import FACILITY, FEW, LARGE, REMOTE_GROUP, Watched
from tools.demo_files import SECONDS_PER_FILE, DemoFiles, files_in, name_of, places, sample

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from flask import Flask

    from src.storage.models import ObjectRef

STATES = ("data", "empty", "down")
PASSWORD = "tapline-demo"  # noqa: S105  it opens nothing but the demo
COMING_KEY = "demo_files"  # where the application keeps the files that are still to come
_MINUTE = 60
_KNOWN = 15 * _MINUTE  # of the large one: how long single files are remembered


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


class DemoPrometheus:
    """Answers the queries of PipelineStats from the habits of the folders."""

    def __init__(self, state: str, running: str, watched: tuple[Watched, ...]) -> None:
        self._state = state
        self._running = running
        self._watched = watched
        self._sums: dict[str, tuple[int, list[tuple[int, int]]]] = {}

    def query(self, promql: str) -> PrometheusQueryResult:
        now = int(time.time())
        fixed = {
            "tapline_config_info": ({"fingerprint": self._running}, 1),
            "sum(tapline_workers_active)": ({}, min(8, 1 + len(self._watched) // 12 + now // 10 % 2)),
            "max(tapline_worker_pool_size)": ({}, 8),
        }
        if promql.startswith("(max("):
            return self._answer([{"metric": {}, "value": [0, "1"]}])
        if promql in fixed:
            labels, value = fixed[promql]
            return self._answer([{"metric": labels, "value": [0, str(value)]}])
        if promql.startswith("sum(tapline_tasks_created_total offset"):
            return self._answer([{"metric": {}, "value": [0, "0"]}])  # Nothing waits for long.
        if promql.startswith("sum(tapline_tasks_created_total)"):
            return self._answer([{"metric": {}, "value": [0, str(now // 10 % 4)]}])
        if promql == "tapline_client_up":
            return self._answer(
                [{"metric": {"client": REMOTE_GROUP}, "value": [0, "1"]}] if self._watched != FEW else []
            )
        window = int(promql.rsplit("[", 1)[1].split("s]")[0])
        rows = self._grouped(promql)
        return self._answer(
            [
                {"metric": labels, "value": [0, str(self._amounts(promql, own, [now], window)[0])]}
                for labels, own in rows
            ]
        )

    def query_range(self, promql: str, start: str, end: str, step: str = "60") -> PrometheusQueryResult:
        width = int(step)
        times = range(int(start), int(end) + 1, width)
        return self._answer(
            [
                {
                    "metric": labels,
                    "values": [
                        [at, str(amount)]
                        for at, amount in zip(times, self._amounts(promql, own, times, width), strict=True)
                    ],
                }
                for labels, own in self._grouped(promql)
            ]
        )

    def _grouped(self, promql: str) -> list[tuple[dict[str, str], list[Watched]]]:
        """Return the folders every row of the answer is about, by the label the query groups by."""
        if "by (directory_key)" in promql:
            return [({"directory_key": folder.key}, [folder]) for folder in self._watched]
        if "by (processor_name)" in promql:
            return [
                ({"processor_name": name}, [folder for folder in self._watched if folder.processor == name])
                for name in dict.fromkeys(folder.processor for folder in self._watched)
            ]
        return [({}, list(self._watched))]

    def _amounts(self, promql: str, folders: list[Watched], ends: Sequence[int], width: int) -> list[float]:
        """Return the files, or the seconds they took, in a window of ``width`` seconds before each end."""
        side = 1 if "failed" in promql else 0
        spans = [((end - width) // _MINUTE, end // _MINUTE) for end in ends]
        totals = [0.0] * len(spans)
        for folder in folders:
            weight = SECONDS_PER_FILE[folder.processor] if "seconds_sum" in promql and not side else 1
            first, sums = self._until(folder, spans[0][0], spans[-1][1])
            for i, (begin, end) in enumerate(spans):
                totals[i] += (sums[end - first][side] - sums[begin - first][side]) * weight
        return totals

    def _until(self, folder: Watched, begin: int, end: int) -> tuple[int, list[tuple[int, int]]]:
        """Return the first minute that was asked for, and how many files completed and failed from there on."""
        first, sums = self._sums.get(folder.key, (begin, [(0, 0)]))
        if begin < first:
            first, sums = begin, [(0, 0)]
        self._sums[folder.key] = first, sums
        while len(sums) <= end - first:
            completed, failed = files_in(folder, first + len(sums) - 1)
            sums.append((sums[-1][0] + completed, sums[-1][1] + failed))
        return first, sums

    def _answer(self, rows: list[dict[str, Any]]) -> PrometheusQueryResult:
        if self._state == "down":
            return PrometheusQueryResult(success=False, data={"status": "error", "data": {"result": []}})
        result = [] if self._state == "empty" else rows
        return PrometheusQueryResult(success=True, data={"status": "success", "data": {"result": result}})


def _keep_going(files: DemoFiles) -> None:
    """Let files come in for as long as the demo runs."""
    while True:
        time.sleep(_MINUTE - time.time() % _MINUTE + 0.1)
        files.catch_up(time.time())


def _write_routes(config: Path, watched: tuple[Watched, ...]) -> None:
    """Watch the folders of the demo instead of the shipped ones."""
    routes = load_routes_toml(config / "routes.toml", config_root=config)
    versions = {route.algorithm: route.version for route in routes.values()}
    text = (config / "pipeline.toml").read_text()
    before, rest = text.split("[directories]", 1)
    after = rest[rest.index("\n[") :] if "\n[" in rest else ""
    paths = "\n".join(f'{one.key} = "input/{one.path}"' for one in watched)
    (config / "pipeline.toml").write_text(f"{before}[directories]\n{paths}\n{after}")
    (config / "routes.toml").write_text(
        "\n".join(
            f'[route.{one.key}]\nalgorithm = "{one.processor}"\nversion = "{versions.get(one.processor, "1.0.0")}"\n'
            f'settings = "algorithms/{one.processor}.toml"\n'
            for one in watched
        )
    )
    remote = [one for one in watched if one.group == REMOTE_GROUP]
    key = b"".join(len(part).to_bytes(4, "big") + part for part in (b"ssh-ed25519", bytes(32)))  # of no real device
    clients = (
        f'[client.{REMOTE_GROUP}]\naddress = "192.0.2.20"\nuser = "camera"\n'
        f'host_key = "ssh-ed25519 {base64.b64encode(key).decode()}"\n'
    )
    (config / "clients.toml").write_text(
        clients
        + "".join(f'\n[folder.{one.key}]\nclient = "{REMOTE_GROUP}"\npath = "/data/{one.name}"\n' for one in remote)
    )


@lru_cache(maxsize=2)
def _prepared(watched: tuple[Watched, ...]) -> Path:
    """Return a copy of the shipped settings, which the demo may change, with one user per role and a short history."""
    place = Path(tempfile.mkdtemp(prefix="tapline-demo-"))
    atexit.register(shutil.rmtree, place, ignore_errors=True)
    shutil.copytree(api_server.CONFIG_ROOT, place / "src/config", ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    shutil.copytree("src/algorithms", place / "src/algorithms", ignore=shutil.ignore_patterns("__pycache__"))  # to read
    if watched != FEW:
        _write_routes(place / "src/config", watched)
    for one in watched:  # to try settings with
        folder = place / "input" / one.path
        folder.mkdir(parents=True)
        for variant in range(6):
            (folder / name_of(one.processor, variant)).write_bytes(sample(one.processor, variant))
    access = open_access(place / "data/dashboard.db", place / "src/config", allow_clients=False)
    for role in Role:
        access.accounts.create(role.value, role, COMMAND_LINE, PASSWORD)
    editor = Caller("editor", Role.EDITOR)
    setting = ("algorithms/image_quality.toml", "thresholds.min_sharpness")
    access.editor.apply([Change(*setting, 100.0, 140.0)], editor, "Blurred images passed")
    access.editor.apply([Change(*setting, 140.0, 100.0)], editor, "Good images of dark parts were rejected")
    return place


def create_demo(state: str, seconds: int = 4000, watched: tuple[Watched, ...] = FEW) -> Flask:
    """Wire the real application to made-up services. Something was measured for this many seconds."""
    storage: Any = DemoStorage(reachable=state != "down")
    api_server.app.extensions.pop(COMING_KEY, None)
    if state == "data":
        now = time.time()
        known = now - (seconds if watched == FEW else min(seconds, _KNOWN if watched == LARGE.folders else 2 * 3600))
        files = DemoFiles(storage, watched, now - seconds, known)
        files.catch_up(now)
        api_server.app.extensions[COMING_KEY] = files
    place = Path(tempfile.mkdtemp(prefix="tapline-demo-"))
    atexit.register(shutil.rmtree, place, ignore_errors=True)
    shutil.copytree(_prepared(watched), place, dirs_exist_ok=True)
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
    api_server.app.extensions[ORIGINALS_KEY] = Originals(history, places(watched))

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
    prometheus: Any = DemoPrometheus(state, fingerprint(config), watched)
    api_server.app.extensions[ACCESS_KEY] = open_access(place / "data/dashboard.db", config, allow_clients=False)
    api_server.app.extensions[SIGN_IN_KEY] = False  # On purpose, for every address: there is nothing real to see.
    stats, setup = PipelineStats(prometheus), SetupService(config, prometheus)
    api_server.app.extensions[EXTENSION_KEY] = PipelineServices(
        stats=stats,
        status=StatusService(checks),
        setup=setup,
        signals=SignalService(stats, setup.folders, setup.clients_up, lambda: discovery, lambda: history),
    )
    return api_server.app


def main(argv: list[str] | None = None) -> None:
    """Serve the demo, on the local machine unless told otherwise."""
    parser = argparse.ArgumentParser(description="Run the dashboard with made-up data.")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--small", action="store_true", help="five folders with pictures only")
    size.add_argument("--large", action="store_true", help="more than a thousand folders")
    parser.add_argument("--state", choices=STATES, default="data")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on, for example to open it on a phone")
    parser.add_argument("--port", type=int, default=api_server.PORT)
    args = parser.parse_args(argv)
    watched = FEW if args.small else LARGE.folders if args.large else FACILITY.folders
    app = create_demo(args.state, seconds=(8 if args.large else 24) * 3600, watched=watched)
    if COMING_KEY in app.extensions:
        app.extensions[EXTENSION_KEY].signals.describe(6 * 3600)  # Whoever comes first does not wait for the past day.
        threading.Thread(target=_keep_going, args=(app.extensions[COMING_KEY],), daemon=True).start()
    print(f"The demo: http://{args.host}:{args.port}", flush=True)  # noqa: T201
    print(f"Sign in as viewer, editor or admin with the password {PASSWORD}", flush=True)  # noqa: T201
    serve(app, args.host, args.port)


if __name__ == "__main__":
    main()
