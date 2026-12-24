"""Unit tests for Flask API server."""

import json
import os
import socket
import time
from unittest.mock import MagicMock, patch

import pytest
from urllib3.exceptions import HTTPError

from src.audit.check import LogCheck
from src.domain.evaluation import mask_to_kind_names
from src.visualization import api_server
from src.visualization.api_server import app
from src.visualization.constants import ALLOWED_BUCKETS, MAX_TIME_RANGE_MINUTES
from src.visualization.reading import SIGN_IN_KEY
from tools.demo import DemoStorage


@pytest.fixture
def client(monkeypatch):
    """Create a test client for the Flask app, which everybody may look at."""
    app.config["TESTING"] = True
    monkeypatch.setitem(app.extensions, SIGN_IN_KEY, value=False)
    with app.test_client() as client:
        yield client


class TestMaskToKindNames:
    def test_empty_mask(self) -> None:
        result = mask_to_kind_names(0)
        assert result == ()

    def test_single_kind(self) -> None:
        result = mask_to_kind_names(1)
        assert "STATS" in result

    def test_multiple_kinds(self) -> None:
        result = mask_to_kind_names(3)
        assert "STATS" in result
        assert "HISTOGRAM" in result

    def test_all_common_kinds(self) -> None:
        result = mask_to_kind_names(15)
        assert len(result) >= 4


class TestHealthEndpoint:
    def test_health_check(self, client) -> None:
        response = client.get("/api/health")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert "status" in data
        assert data["status"] == "ok"


class TestSecurityHeaders:
    def test_security_headers_present(self, client) -> None:
        response = client.get("/api/health")

        assert "X-Content-Type-Options" in response.headers
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert "X-Frame-Options" in response.headers
        assert response.headers["X-Frame-Options"] == "DENY"
        assert "X-XSS-Protection" in response.headers

    def test_cache_headers_on_api(self, client) -> None:
        response = client.get("/api/health")

        assert "Cache-Control" in response.headers
        assert "no-cache" in response.headers["Cache-Control"]

    def test_csp_header(self, client) -> None:
        response = client.get("/api/health")

        assert "Content-Security-Policy" in response.headers
        csp = response.headers["Content-Security-Policy"]
        assert "default-src 'self'" in csp


class TestDashboardRoutes:
    def test_serve_dashboard(self, client) -> None:
        response = client.get("/")

        assert response.status_code == 200
        assert b"<title>Tapline</title>" in response.data


class TestStartup:
    def test_storage_is_retried_until_it_answers(self) -> None:
        connect = MagicMock(side_effect=[ConnectionError, ConnectionError, None])
        waits: list[float] = []

        api_server.keep_trying(connect, waits.append)

        assert connect.call_count == 3
        assert waits == [10.0, 10.0]


class TestJson:
    def test_stored_documents_keep_their_order(self) -> None:
        with app.app_context():
            assert app.json.dumps({"b": 1, "a": 2}) == '{"b": 1, "a": 2}'

    def test_one_value_that_is_not_finite_does_not_break_the_answer(self) -> None:
        with app.app_context():
            assert app.json.dumps({"a": [float("nan"), 1.5], "b": (float("inf"),)}) == '{"a": [null, 1.5], "b": [null]}'


class TestAddress:
    @pytest.mark.parametrize(
        ("variables", "host", "needs_user"),
        [
            ({}, "127.0.0.1", False),
            ({"DASHBOARD_HOST": ""}, "127.0.0.1", False),
            ({"DASHBOARD_HOST": "192.0.2.7"}, "192.0.2.7", True),
            ({"DASHBOARD_BEHIND_PROXY": "true"}, "127.0.0.1", True),
        ],
    )
    def test_only_the_local_machine_is_served_unless_configured_and_others_need_a_user(
        self, monkeypatch, variables: dict[str, str], host: str, needs_user: bool
    ) -> None:
        for name in ("DASHBOARD_HOST", "DASHBOARD_BEHIND_PROXY"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setitem(app.extensions, SIGN_IN_KEY, value=None)
        with (
            patch.dict(os.environ, variables),
            patch.object(api_server, "configure"),
            patch.object(api_server, "load_dotenv"),
            patch.object(api_server, "trust_proxy") as trust,
            patch.object(api_server, "serve") as serve,
        ):
            api_server.main()

        assert serve.call_args.args[1] == host
        assert app.extensions[SIGN_IN_KEY] is needs_user
        assert trust.called is serve.call_args.kwargs["behind_proxy"] is ("DASHBOARD_BEHIND_PROXY" in variables)


class TestChecks:
    def test_every_service_is_asked_with_its_own_check(self) -> None:
        names = {"Pipeline": "check_pipeline", "Kafka": "check_kafka", "Storage": "check_minio"}
        names["Prometheus"] = "check_prometheus"
        for name, function in names.items():
            with patch.object(api_server, function, return_value=("up", function)) as asked:
                checks = api_server.build_checks(MagicMock(), MagicMock(), MagicMock(security_protocol="PLAINTEXT"), {})
                assert {check.name: check for check in checks}[name].ask() == ("up", function)
                asked.assert_called_once()


class TestImpatientClient:
    def test_a_storage_that_hangs_is_given_up_before_the_page_gives_up(self) -> None:
        with socket.create_server(("127.0.0.1", 0)) as silent:
            client = api_server.impatient_client(read_timeout=0.1)
            started = time.perf_counter()

            with pytest.raises(HTTPError):
                client.request("GET", f"http://127.0.0.1:{silent.getsockname()[1]}/")

        assert time.perf_counter() - started < 1

    def test_storage_uses_it(self) -> None:
        with (
            patch.object(api_server, "MinioStorageService") as storage,
            patch.multiple(
                api_server, init_metrics_bp=MagicMock(), init_artifacts_bp=MagicMock(), init_audit_bp=MagicMock()
            ),
        ):
            api_server.connect_storage(MagicMock(), MagicMock(), {}, MagicMock())

        timeout = storage.call_args.args[1].connection_pool_kw["timeout"]
        assert (timeout.connect_timeout, timeout.read_timeout) == (2.0, 5.0)


class TestLinks:
    def test_links_come_from_the_configuration(self, tmp_path) -> None:
        config = tmp_path / "dashboard.toml"
        config.write_text('[links]\nkafka = "https://kafka.example"\nminio = ""\n')

        assert api_server.load_links(config) == {"kafka": "https://kafka.example"}

    def test_link_must_be_a_web_address(self, tmp_path) -> None:
        config = tmp_path / "dashboard.toml"
        config.write_text('[links]\nkafka = "javascript:alert(1)"\n')

        with pytest.raises(ValueError, match="kafka"):
            api_server.load_links(config)


class TestNoWayAroundTheDashboard:
    @pytest.mark.parametrize(
        "path",
        [
            "prometheus/query?query=up",
            "prometheus/query_range?query=up&start=1&end=2",
            "kafka/health",
            "jaeger/services",
            "audit/stats",
        ],
    )
    def test_other_services_cannot_be_asked_through_it(self, client, path: str) -> None:
        assert client.get(f"/api/{path}").status_code == 404


class TestPrometheusAddress:
    @pytest.mark.parametrize(
        ("variables", "url"),
        [
            ({}, "http://localhost:9091"),
            ({"PROMETHEUS_URL": "https://metrics.example/prom/"}, "https://metrics.example/prom"),
        ],
    )
    def test_it_comes_from_the_environment(self, monkeypatch, variables: dict[str, str], url: str) -> None:
        monkeypatch.delenv("PROMETHEUS_URL", raising=False)
        for name, value in variables.items():
            monkeypatch.setenv(name, value)

        assert api_server.connect_prometheus().base_url == url

    def test_it_must_be_a_web_address(self, monkeypatch) -> None:
        monkeypatch.setenv("PROMETHEUS_URL", "localhost:9091")

        with pytest.raises(ValueError, match="PROMETHEUS_URL"):
            api_server.connect_prometheus()


class TestDirectoriesEndpoint:
    @patch("src.visualization.routes.metrics._discovery", None)
    def test_directories_not_initialized(self, client) -> None:
        response = client.get("/api/directories")

        assert response.status_code == 503

    @patch("src.visualization.routes.metrics._discovery")
    def test_directories_success(self, mock_discovery, client) -> None:
        mock_dir = MagicMock()
        mock_dir.key = "path0"
        mock_dir.path = "/data/images"
        mock_discovery.list_directories.return_value = [mock_dir]

        response = client.get("/api/directories")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert "directories" in data


class TestAlgorithmsEndpoint:
    @patch("src.visualization.routes.metrics._discovery", None)
    def test_algorithms_not_initialized(self, client) -> None:
        response = client.get("/api/algorithms")

        assert response.status_code == 503

    @patch("src.visualization.routes.metrics._discovery")
    def test_algorithms_success(self, mock_discovery, client) -> None:
        mock_algo = MagicMock()
        mock_algo.name = "analysis_probe"
        mock_algo.version = "1.0.0"
        mock_algo.settings_path = "/config/algo.toml"
        mock_discovery.list_algorithms.return_value = [mock_algo]

        response = client.get("/api/algorithms")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert "algorithms" in data


class TestRoutesEndpoint:
    @patch("src.visualization.routes.metrics._discovery", None)
    def test_routes_not_initialized(self, client) -> None:
        response = client.get("/api/routes")

        assert response.status_code == 503


class TestMetricsEndpoint:
    @patch("src.visualization.routes.metrics._discovery", None)
    def test_metrics_not_initialized(self, client) -> None:
        response = client.get("/api/metrics")

        assert response.status_code == 503

    @patch("src.visualization.routes.metrics._discovery")
    def test_metrics_success(self, mock_discovery, client) -> None:
        mock_metric = MagicMock()
        mock_metric.metric_name = "accuracy"
        mock_metric.processor_name = "test_processor"
        mock_metric.processor_version = "1.0.0"
        mock_metric.aggregation_mask = 1
        mock_metric.aggregation_types = ["STATS"]
        mock_metric.summary = {"count": 10, "mean": 0.95}
        mock_metric.artifact_key = "aggregates/ab/cd/hash123"
        mock_discovery.is_complete.return_value = True
        mock_discovery.has_older_results.return_value = False
        mock_discovery.discover_metrics_from_minio.return_value = [mock_metric]

        response = client.get("/api/metrics")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert "metrics" in data
        assert data["count"] == 1

    @patch("src.visualization.routes.metrics._discovery")
    def test_metrics_with_time_range_filter(self, mock_discovery, client) -> None:
        mock_discovery.is_complete.return_value = True
        mock_discovery.has_older_results.return_value = False
        mock_discovery.discover_metrics_from_minio.return_value = []

        response = client.get("/api/metrics?time_range=60")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["time_range_minutes"] == 60

    @patch("src.visualization.routes.metrics._discovery")
    def test_metrics_with_invalid_time_range(self, mock_discovery, client) -> None:
        mock_discovery.is_complete.return_value = True
        mock_discovery.has_older_results.return_value = False
        mock_discovery.discover_metrics_from_minio.return_value = []

        response = client.get("/api/metrics?time_range=-1")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["time_range_minutes"] is None

    @patch("src.visualization.routes.metrics._discovery")
    def test_metrics_with_excessive_time_range(self, mock_discovery, client) -> None:
        mock_discovery.is_complete.return_value = True
        mock_discovery.has_older_results.return_value = False
        mock_discovery.discover_metrics_from_minio.return_value = []

        response = client.get(f"/api/metrics?time_range={MAX_TIME_RANGE_MINUTES + 100}")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["time_range_minutes"] is None


class TestMetricDataEndpoint:
    @patch("src.visualization.routes.metrics._discovery", None)
    def test_metric_data_not_initialized(self, client) -> None:
        response = client.get("/api/metrics/accuracy/data")

        assert response.status_code == 503

    @patch("src.visualization.routes.metrics._artifact_computer")
    @patch("src.visualization.routes.metrics._discovery")
    def test_metric_data_not_found(self, mock_discovery, mock_computer, client) -> None:
        mock_discovery.is_complete.return_value = True
        mock_discovery.has_older_results.return_value = False
        mock_discovery.discover_metrics_from_minio.return_value = []

        response = client.get("/api/metrics/nonexistent/data")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data.get("no_data") is True


class TestBucketsEndpoint:
    @patch("src.visualization.routes.metrics._storage", None)
    def test_buckets_not_initialized(self, client) -> None:
        response = client.get("/api/buckets")

        assert response.status_code == 503

    @patch("src.visualization.routes.metrics._storage")
    def test_buckets_success(self, mock_storage, client) -> None:
        mock_storage.list_objects.return_value = [{"key": "test.json", "size": 100}]

        response = client.get("/api/buckets")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert "buckets" in data


class TestArtifactsEndpoint:
    @patch("src.visualization.routes.metrics._storage", None)
    def test_list_artifacts_not_initialized(self, client) -> None:
        response = client.get("/api/artifacts")

        assert response.status_code == 503

    @patch("src.visualization.routes.metrics._storage")
    def test_list_artifacts_invalid_bucket(self, mock_storage, client) -> None:
        response = client.get("/api/artifacts?bucket=invalid_bucket")

        assert response.status_code == 400

    @patch("src.visualization.routes.metrics._storage")
    def test_list_artifacts_path_traversal(self, mock_storage, client) -> None:
        response = client.get("/api/artifacts?prefix=../../../etc")

        assert response.status_code == 400

    @patch("src.visualization.routes.metrics._storage")
    def test_list_artifacts_success(self, mock_storage, client) -> None:
        mock_storage.list_objects.return_value = [{"key": "test.json"}]

        response = client.get("/api/artifacts?bucket=artifacts")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert "objects" in data


class TestGetArtifactEndpoint:
    @patch("src.visualization.routes.artifacts._storage", None)
    def test_get_artifact_not_initialized(self, client) -> None:
        response = client.get("/api/artifact/artifacts/ab/cd/hash123")

        assert response.status_code == 503

    @patch("src.visualization.routes.artifacts._storage")
    def test_get_artifact_invalid_bucket(self, mock_storage, client) -> None:
        response = client.get("/api/artifact/invalid_bucket/key123")

        assert response.status_code == 400

    @patch("src.visualization.routes.artifacts._storage")
    def test_get_artifact_path_traversal(self, mock_storage, client) -> None:
        response = client.get("/api/artifact/artifacts/../../../etc/passwd")

        assert response.status_code == 400

    @patch("src.visualization.routes.artifacts._storage")
    def test_get_artifact_leading_slash(self, mock_storage, client) -> None:
        # Flask normalizes double slashes with a redirect, so test path traversal in key
        response = client.get("/api/artifact/artifacts/%2F..%2F..%2Fetc%2Fpasswd")

        # Should be 400 or 404, but definitely not 200 with content
        assert response.status_code in [400, 404, 308]

    @patch("src.visualization.routes.artifacts._storage")
    def test_get_artifact_not_found(self, mock_storage, client) -> None:
        mock_storage.get_object_info.return_value = None
        mock_storage.retrieve_by_key.return_value = None

        response = client.get("/api/artifact/artifacts/ab/cd/hash123")

        assert response.status_code == 404

    @patch("src.visualization.routes.artifacts._storage")
    def test_get_artifact_json_content(self, mock_storage, client) -> None:
        mock_storage.get_object_info.return_value = {"content_type": "application/json", "metadata": {}}
        mock_storage.retrieve_by_key.return_value = b'{"key": "value"}'

        response = client.get("/api/artifact/artifacts/ab/cd/hash123")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["content"]["data"] == {"key": "value"}

    @patch("src.visualization.routes.artifacts._storage")
    def test_get_artifact_binary_content(self, mock_storage, client) -> None:
        mock_storage.get_object_info.return_value = {"content_type": "application/octet-stream", "metadata": {}}
        mock_storage.retrieve_by_key.return_value = b"\x00\x01\x02\x03"

        response = client.get("/api/artifact/artifacts/ab/cd/hash123")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["content"]["type"] == "binary"


class TestAuditEndpoints:
    @patch("src.visualization.routes.audit._check", None)
    def test_audit_verify_not_initialized(self, client) -> None:
        response = client.get("/api/audit/verify")

        assert response.status_code == 503

    @patch("src.visualization.routes.audit._check", LogCheck(DemoStorage(reachable=True)))
    def test_audit_verify_no_events(self, client) -> None:
        response = client.get("/api/audit/verify")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert "status" in data


class TestAllowedBuckets:
    def test_allowed_buckets_contains_expected(self) -> None:
        assert "artifacts" in ALLOWED_BUCKETS
        assert "inputs" in ALLOWED_BUCKETS
        assert "aggregates" in ALLOWED_BUCKETS
        assert "metric-values" in ALLOWED_BUCKETS

    def test_allowed_buckets_excludes_internal(self) -> None:
        # Should not include internal buckets
        assert "private" not in ALLOWED_BUCKETS
        assert "system" not in ALLOWED_BUCKETS
