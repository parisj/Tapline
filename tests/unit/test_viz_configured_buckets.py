"""The dashboard reads the buckets the configuration names."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.storage.metric_documents import Metric, document_key
from src.visualization.api_server import app
from src.visualization.discovery import DiscoveryService
from src.visualization.reading import SIGN_IN_KEY
from src.visualization.routes import artifacts, audit, metrics
from src.visualization.services import ArtifactComputer
from src.visualization.viewers import get_default_viewer_registry
from tools.demo import DemoStorage

NAMES = {name: f"prod-{name}" for name in ("artifacts", "inputs", "aggregates", "metric-values", "audit")}
METRIC = {"processor_name": "p", "processor_version": "1", "metric_name": "m", "values": [1, 2]}
METRIC_KEY = document_key(Metric.of(METRIC), 0, "k")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(app.extensions, SIGN_IN_KEY, value=False)
    storage = DemoStorage(reachable=True)
    storage.buckets = NAMES
    storage.put("prod-artifacts", "ab/r", b"{}", "application/json", 0, task_id="t1", name="r.json")
    storage.put("prod-aggregates", METRIC_KEY, json.dumps(METRIC).encode(), "application/json", 0)
    discovery = DiscoveryService(SimpleNamespace(directories={}), {}, storage)
    metrics.init_blueprint(storage, discovery, ArtifactComputer())
    artifacts.init_blueprint(storage, discovery, get_default_viewer_registry())
    audit.init_blueprint(storage)
    yield app.test_client()
    metrics.init_blueprint(None, None, None)
    artifacts.init_blueprint(None, None, None)
    audit.init_blueprint(None)


def test_every_page_reads_the_configured_buckets(client) -> None:
    [task] = client.get("/api/tasks").get_json()["tasks"]
    [artifact] = task["artifacts"]
    path = f"{artifact['bucket']}/{artifact['key']}"

    assert client.get(f"/api/artifacts/view/{path}").get_json()["data"] == {}
    assert client.get(f"/api/artifact/{path}?raw=true").data == b"{}"
    assert [m["metric_name"] for m in client.get("/api/metrics").get_json()["metrics"]] == ["m"]
    assert client.get("/api/artifacts?bucket=artifacts").get_json()["count"] == 1
    counts = {bucket["name"]: bucket["object_count"] for bucket in client.get("/api/buckets").get_json()["buckets"]}
    assert counts == {"artifacts": 1, "inputs": 0, "aggregates": 1, "metric-values": 0}
    assert client.get("/api/audit/verify").status_code == 200
