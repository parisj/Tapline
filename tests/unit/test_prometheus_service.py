"""Unit tests for PrometheusService.

Tests for:
- Health check
- Query execution
- Range queries
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from src.visualization.services.prometheus_service import (
    PrometheusQueryResult,
    PrometheusService,
)


class TestPrometheusQueryResult:
    """Tests for PrometheusQueryResult dataclass."""

    def test_success_result(self) -> None:
        result = PrometheusQueryResult(
            success=True,
            data={"status": "success", "data": {"result": []}},
        )

        assert result.success is True
        assert result.error is None

    def test_error_result(self) -> None:
        result = PrometheusQueryResult(
            success=False,
            data={"status": "error"},
            error="Connection failed",
        )

        assert result.success is False
        assert result.error == "Connection failed"


class TestPrometheusService:
    """Tests for PrometheusService."""

    def test_init_sets_base_url(self) -> None:
        service = PrometheusService("http://prometheus:9090")

        assert service.base_url == "http://prometheus:9090"
        assert service.timeout == 10

    def test_init_strips_trailing_slash(self) -> None:
        service = PrometheusService("http://prometheus:9090/")

        assert service.base_url == "http://prometheus:9090"

    def test_init_with_custom_timeout(self) -> None:
        service = PrometheusService("http://localhost:9091", timeout=30)

        assert service.timeout == 30

    @patch("src.visualization.services.prometheus_service.requests")
    def test_is_healthy_returns_true_when_available(self, mock_requests: MagicMock) -> None:
        mock_requests.get.return_value.ok = True

        service = PrometheusService()
        result = service.is_healthy()

        assert result is True
        mock_requests.get.assert_called_once()

    @patch("src.visualization.services.prometheus_service.requests")
    def test_is_healthy_returns_false_on_error(self, mock_requests: MagicMock) -> None:
        mock_requests.get.side_effect = Exception("Connection refused")
        mock_requests.RequestException = Exception

        service = PrometheusService()
        result = service.is_healthy()

        assert result is False

    @patch("src.visualization.services.prometheus_service.requests")
    def test_query_returns_success_result(self, mock_requests: MagicMock) -> None:
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": "success",
            "data": {"result": [{"value": [1234567890, "42"]}]},
        }
        mock_requests.get.return_value = mock_response

        service = PrometheusService()
        result = service.query("up")

        assert result.success is True
        assert result.data["status"] == "success"

    @patch("src.visualization.services.prometheus_service.requests")
    def test_query_returns_error_result_on_exception(self, mock_requests: MagicMock) -> None:
        mock_requests.get.side_effect = Exception("Network error")
        mock_requests.RequestException = Exception

        service = PrometheusService()
        result = service.query("up")

        assert result.success is False
        assert result.error is not None

    @patch("src.visualization.services.prometheus_service.requests")
    def test_query_range_returns_success(self, mock_requests: MagicMock) -> None:
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "status": "success",
            "data": {"result": []},
        }
        mock_requests.get.return_value = mock_response

        service = PrometheusService()
        result = service.query_range("up", "1234567890", "1234567900", "60")

        assert result.success is True
        mock_requests.get.assert_called_once()
