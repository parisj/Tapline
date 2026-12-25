"""Flask server for the Tapline dashboard: the page itself and the JSON it reads.

Run with: python -m src.visualization.api_server
Or: pixi run dashboard
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import urllib3
from dotenv import load_dotenv
from flask import Flask, Response, send_from_directory
from minio import Minio
from werkzeug.middleware.proxy_fix import ProxyFix

from src.access.store import default_path
from src.audit.check import LogCheck
from src.audit.files import FileCheck
from src.config.base import get_section, load_toml
from src.config.loader import load_runtime_config
from src.dispatch.routes import load_routes_toml
from src.storage.config import MinioConfig, load_minio_config
from src.storage.minio_service import MinioStorageService
from src.streaming.config import build_security_config, load_kafka_config
from src.utils.logging import get_logger
from src.visualization.discovery import DiscoveryService
from src.visualization.json_provider import DashboardJson
from src.visualization.middleware import register_middleware
from src.visualization.reading import SIGN_IN_KEY, load_reading, needs_sign_in
from src.visualization.routes import (
    access_bp,
    artifacts_bp,
    audit_bp,
    files_bp,
    integrity_bp,
    mcp_bp,
    metrics_bp,
    pipeline_bp,
)
from src.visualization.routes.access import ACCESS_KEY, open_access, refuse_strangers
from src.visualization.routes.artifacts import init_blueprint as init_artifacts_bp
from src.visualization.routes.audit import init_blueprint as init_audit_bp
from src.visualization.routes.files import FILES_KEY, ORIGINALS_KEY
from src.visualization.routes.integrity import INTEGRITY_KEY, IntegrityServices
from src.visualization.routes.metrics import init_blueprint as init_metrics_bp
from src.visualization.routes.pipeline import DISCOVERY_KEY, EXTENSION_KEY, RANGES, PipelineServices
from src.visualization.server import serve
from src.visualization.services import ArtifactComputer, PrometheusService
from src.visualization.services.file_history import FileHistory
from src.visualization.services.originals import Originals
from src.visualization.services.pipeline_stats import PipelineStats
from src.visualization.services.setup_service import SetupService
from src.visualization.services.signals import SignalService
from src.visualization.services.status_service import (
    ServiceCheck,
    StatusService,
    check_kafka,
    check_minio,
    check_pipeline,
    check_prometheus,
)
from src.visualization.viewers import get_default_viewer_registry

if TYPE_CHECKING:
    from collections.abc import Callable

    from src.config.loader import RuntimeConfig
    from src.dispatch.routes import LoadedRoute
    from src.setup.edit import SettingsEditor
    from src.streaming.config import KafkaConfig

logger = get_logger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
CONFIG_ROOT = Path("src/config")
PORT = 5007
_RETRY_SECONDS = 10.0
_WATCH_SECONDS = 5.0

app = Flask(__name__, static_folder=str(STATIC_DIR))
app.json = DashboardJson(app)
register_middleware(app)
app.before_request(refuse_strangers)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024  # Requests change a few settings. Nothing is uploaded.
for blueprint in (access_bp, mcp_bp, metrics_bp, artifacts_bp, audit_bp, files_bp, integrity_bp, pipeline_bp):
    app.register_blueprint(blueprint)


@app.get("/")
def serve_dashboard() -> Response:
    """Serve the page. It loads everything else from /static and /api."""
    return send_from_directory(STATIC_DIR, "index.html")


def build_checks(
    prometheus: PrometheusService,
    minio: Minio,
    kafka: KafkaConfig,
    links: dict[str, str],
) -> list[ServiceCheck]:
    """Say for each service how it is asked and where its own interface is."""
    return [
        ServiceCheck("Pipeline", lambda: check_pipeline(prometheus), links.get("pipeline")),
        ServiceCheck(
            "Kafka",
            lambda: check_kafka(kafka.bootstrap_servers, build_security_config(kafka)),
            links.get("kafka"),
        ),
        ServiceCheck("Storage", lambda: check_minio(minio), links.get("minio")),
        ServiceCheck("Prometheus", lambda: check_prometheus(prometheus), links.get("prometheus")),
    ]


def load_links(path: Path) -> dict[str, str]:
    """Read the addresses of the services' own interfaces, leaving out empty ones."""
    links = {name: url for name, url in get_section(load_toml(path), "links").items() if url}
    for name, url in links.items():
        if not url.startswith(("http://", "https://")):
            msg = f"Link '{name}' in {path} must start with http:// or https://"
            raise ValueError(msg)
    return links


def impatient_client(read_timeout: float) -> urllib3.PoolManager:
    """Someone waits for the page: ask once and give up long before the page does (20 s, see api.js)."""
    return urllib3.PoolManager(timeout=urllib3.Timeout(connect=2.0, read=read_timeout), retries=False)


def _is_on(variable: str) -> bool:
    return os.getenv(variable, "").lower() == "true"


def trust_proxy(app: Flask) -> None:
    """Take the address of the reader and HTTPS from the headers of the one proxy in front of the dashboard.

    Without a proxy anybody could send these headers and pretend to be someone else, so this has to be switched on.
    """
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)  # type: ignore[method-assign]


def connect_prometheus() -> PrometheusService:
    """Use the Prometheus named by PROMETHEUS_URL."""
    url = os.getenv("PROMETHEUS_URL", "http://localhost:9091")
    if not url.startswith(("http://", "https://")):
        msg = f"PROMETHEUS_URL must start with http:// or https://, not '{url}'"
        raise ValueError(msg)
    return PrometheusService(url)


def connect_storage(
    minio: MinioConfig, runtime: RuntimeConfig, routes: dict[str, LoadedRoute], prometheus: PrometheusService
) -> None:
    """Connect to the storage and give the endpoints that read stored data what they need."""
    storage = MinioStorageService(minio, impatient_client(read_timeout=5.0))
    discovery = DiscoveryService(runtime, routes, storage)
    init_metrics_bp(storage, discovery, ArtifactComputer())
    init_artifacts_bp(storage, discovery, get_default_viewer_registry())
    checks = IntegrityServices(LogCheck(storage), FileCheck(storage))
    init_audit_bp(storage, prometheus, checks.events)
    app.extensions[INTEGRITY_KEY] = checks
    history = FileHistory(storage, {key: route.algorithm for key, route in routes.items()})
    app.extensions[ORIGINALS_KEY] = Originals(history, runtime.directories)
    app.extensions[FILES_KEY] = history
    app.extensions[DISCOVERY_KEY] = discovery
    logger.info("Dashboard connected to the storage at %s", minio.endpoint)


def keep_trying(connect: Callable[[], None], wait: Callable[[float], None] = time.sleep) -> None:
    """Call ``connect`` until it succeeds, so that the dashboard may start before the storage."""
    while True:
        try:
            connect()
        except Exception as error:  # The client raises urllib3, S3 and socket errors here; all mean "not yet".
            logger.warning("Storage is not available, trying again in %.0f s: %s", _RETRY_SECONDS, error)
            wait(_RETRY_SECONDS)
        else:
            return


def watch_files(editor: SettingsEditor, wait: Callable[[float], None] = time.sleep) -> None:
    """Look every few seconds whether someone changed the settings without the dashboard, so that it is logged."""
    while True:
        try:
            editor.notice_outside_changes()
        except Exception:  # The log must go on after a full disk or a busy database.
            logger.exception("Changes of the settings files could not be logged, trying again")
        wait(_WATCH_SECONDS)


def configure() -> None:
    """Load the configuration and wire the services. Raises when the configuration is wrong."""
    runtime = load_runtime_config(CONFIG_ROOT / "pipeline.toml")
    routes = load_routes_toml(CONFIG_ROOT / "routes.toml", config_root=CONFIG_ROOT)
    minio = load_minio_config(CONFIG_ROOT / "minio.toml")
    kafka = load_kafka_config(CONFIG_ROOT / "kafka.toml")
    links = load_links(CONFIG_ROOT / "dashboard.toml")

    prometheus = connect_prometheus()
    probe = Minio(
        minio.endpoint,
        access_key=minio.access_key,
        secret_key=minio.secret_key,
        secure=minio.secure,
        region=minio.region,
        http_client=impatient_client(read_timeout=3.0),
    )
    stats, setup = PipelineStats(prometheus), SetupService(CONFIG_ROOT, prometheus)
    app.extensions[EXTENSION_KEY] = PipelineServices(
        stats=stats,
        status=StatusService(build_checks(prometheus, probe, kafka, links)),
        setup=setup,
        signals=SignalService(
            stats,
            setup.folders,
            setup.clients_up,
            discovery=lambda: app.extensions.get(DISCOVERY_KEY),
            history=lambda: app.extensions.get(FILES_KEY),
        ),
    )
    access = open_access(default_path(), CONFIG_ROOT, allow_code=_is_on("DASHBOARD_ALLOW_CODE"))
    app.extensions[ACCESS_KEY] = access
    threading.Thread(target=watch_files, args=(access.editor,), name="watch-settings", daemon=True).start()

    def connect() -> None:
        connect_storage(minio, runtime, routes, prometheus)
        # The measurements of the past day are read once. Here nobody has to wait for them.
        app.extensions[EXTENSION_KEY].signals.describe(RANGES["6h"])

    threading.Thread(
        target=keep_trying,
        args=(connect,),
        name="connect-storage",
        daemon=True,
    ).start()


def main() -> None:
    """Run the dashboard server."""
    load_dotenv()
    configure()
    behind_proxy = _is_on("DASHBOARD_BEHIND_PROXY")
    if behind_proxy:
        trust_proxy(app)
    host = os.getenv("DASHBOARD_HOST") or "127.0.0.1"
    needed = needs_sign_in(load_reading(CONFIG_ROOT / "dashboard.toml"), host, behind_proxy=behind_proxy)
    app.extensions[SIGN_IN_KEY] = needed
    looking = "looking needs a user" if needed else "everybody who reaches it can look"
    logger.info("Tapline dashboard: http://%s:%d, %s", host, PORT, looking)
    serve(app, host, PORT, behind_proxy=behind_proxy)


if __name__ == "__main__":
    main()
