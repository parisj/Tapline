"""HTTP endpoints behind the overview, processor and system pages."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from flask import Flask

from src.setup.review import Folder
from src.visualization.routes.pipeline import EXTENSION_KEY, PipelineServices, pipeline_bp
from src.visualization.services.pipeline_stats import ProcessorStats
from src.visualization.services.status_service import ServiceStatus


@pytest.fixture
def services() -> PipelineServices:
    setup = MagicMock()
    setup.folders.return_value = [
        Folder("in0", "in/0", "blob", "1.0.0"),
        Folder("in1", "in/1", "blob", "1.0.0"),
        Folder("in2", "in/2", "edge", "1.0.0"),
    ]
    return PipelineServices(stats=MagicMock(), status=MagicMock(), setup=setup, stations=MagicMock())


@pytest.fixture
def client(services: PipelineServices):
    app = Flask(__name__)
    app.register_blueprint(pipeline_bp)
    app.extensions[EXTENSION_KEY] = services
    return app.test_client()


@pytest.mark.parametrize(("query", "seconds"), [("", 3600), ("?range=6h", 21600), ("?range=24h", 86400)])
def test_overview_passes_the_range(client, services: PipelineServices, query: str, seconds: int) -> None:
    services.stats.overview.return_value = {"available": True, "processors": {}}

    body = client.get(f"/api/overview{query}").get_json()

    assert body["available"] is True
    assert [row["name"] for row in body["processors"]] == ["blob", "edge"]  # in the configured order
    services.stats.overview.assert_called_once_with(seconds)


def test_unknown_range_is_rejected(client) -> None:
    response = client.get("/api/overview?range=9y")

    assert response.status_code == 400
    assert "range" in response.get_json()["error"]


def test_status_lists_services(client, services: PipelineServices) -> None:
    services.status.check_all.return_value = [ServiceStatus("Kafka", "up", "3 topics", None)]

    assert client.get("/api/status").get_json() == {
        "services": [{"name": "Kafka", "state": "up", "detail": "3 topics", "url": None}],
    }


def test_processors_join_routes_with_recorded_results(client, services: PipelineServices) -> None:
    services.stats.by_processor.return_value = {"blob": ProcessorStats(completed=3, failed=1, duration_ms=12.5)}

    body = client.get("/api/pipeline/processors?range=24h").get_json()

    assert body["available"] is True
    blob, edge = body["processors"]
    assert blob == {
        "name": "blob",
        "versions": ["1.0.0"],
        "directories": [{"key": "in0", "path": "in/0"}, {"key": "in1", "path": "in/1"}],
        "completed": 3,
        "failed": 1,
        "success_rate": 0.75,
        "duration_ms": 12.5,
    }
    assert (edge["completed"], edge["failed"], edge["success_rate"]) == (0, 0, None)


def test_versions_of_a_processor_share_a_row_because_the_counters_do(client, services: PipelineServices) -> None:
    services.setup.folders.return_value[1] = Folder("in1", "in/1", "blob", "2.0.0")
    services.stats.by_processor.return_value = {"blob": ProcessorStats(completed=3, failed=1, duration_ms=12.5)}

    blob, _edge = client.get("/api/pipeline/processors").get_json()["processors"]

    assert blob["versions"] == ["1.0.0", "2.0.0"]
    assert blob["completed"] == 3


def test_processors_are_listed_without_figures_when_these_are_unknown(client, services: PipelineServices) -> None:
    services.stats.by_processor.return_value = None

    body = client.get("/api/pipeline/processors").get_json()

    assert body["available"] is False
    assert [row["completed"] for row in body["processors"]] == [None, None]


def test_work_of_a_processor_that_is_no_longer_configured_is_still_listed(client, services: PipelineServices) -> None:
    gone = ProcessorStats(completed=500, failed=40, duration_ms=1.0)
    services.stats.by_processor.return_value = {"gone": gone}

    row = client.get("/api/pipeline/processors").get_json()["processors"][-1]

    assert (row["name"], row["completed"], row["failed"], row["directories"]) == ("gone", 500, 40, [])


def test_names_come_from_the_configuration_alone(client, services: PipelineServices) -> None:
    assert client.get("/api/pipeline/names").get_json() == {"names": ["blob", "edge"]}
    services.stats.assert_not_called()
    assert services.stats.mock_calls == []


def test_setup_is_passed_on(client, services: PipelineServices) -> None:
    services.setup.describe.return_value = {"state": "applied", "folders": []}

    assert client.get("/api/setup").get_json() == {"state": "applied", "folders": []}


def test_a_folder_on_another_device_is_shown_as_such(client, services: PipelineServices) -> None:
    services.stats.by_processor.return_value = {}
    services.setup.folders.return_value = [Folder("a", "input/a", "blob", "1", client="pc", remote_path="/scans")]

    [row] = client.get("/api/pipeline/processors").get_json()["processors"]

    assert row["directories"] == [{"key": "a", "path": "pc:/scans"}]
