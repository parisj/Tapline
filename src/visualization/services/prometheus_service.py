"""Asks Prometheus over HTTP."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import requests

from src.utils.logging import get_logger

logger = get_logger(__name__)


@dataclass
class PrometheusQueryResult:
    """Result of a Prometheus query."""

    success: bool
    data: dict[str, Any]
    error: str | None = None


class PrometheusService:
    """Service for interacting with Prometheus API."""

    def __init__(self, base_url: str = "http://localhost:9091", timeout: int = 10) -> None:
        """Initialize Prometheus service.

        Args:
            base_url: Prometheus server URL.
            timeout: Default request timeout in seconds.

        """
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def is_healthy(self) -> bool:
        """Check if Prometheus is reachable.

        Returns:
            True if Prometheus is healthy, False otherwise.

        """
        try:
            resp = requests.get(f"{self.base_url}/-/healthy", timeout=5)
            return bool(resp.ok)
        except requests.RequestException:
            return False

    def query(self, promql: str) -> PrometheusQueryResult:
        """Execute instant PromQL query.

        Args:
            promql: PromQL query string.

        Returns:
            PrometheusQueryResult with success status and data.

        """
        try:
            resp = requests.get(
                f"{self.base_url}/api/v1/query",
                params={"query": promql},
                timeout=self.timeout,
            )
            return PrometheusQueryResult(success=True, data=resp.json())
        except requests.RequestException as e:
            logger.warning("Prometheus query failed: %s", e)
            return PrometheusQueryResult(
                success=False,
                data={"status": "error", "error": str(e), "data": {"result": []}},
                error=str(e),
            )

    def query_range(
        self,
        promql: str,
        start: str,
        end: str,
        step: str = "60",
    ) -> PrometheusQueryResult:
        """Execute range PromQL query.

        Args:
            promql: PromQL query string.
            start: Start time (Unix timestamp or RFC3339).
            end: End time (Unix timestamp or RFC3339).
            step: Query resolution step.

        Returns:
            PrometheusQueryResult with success status and data.

        """
        try:
            resp = requests.get(
                f"{self.base_url}/api/v1/query_range",
                params={"query": promql, "start": start, "end": end, "step": step},
                timeout=30,
            )
            return PrometheusQueryResult(success=True, data=resp.json())
        except requests.RequestException as e:
            logger.warning("Prometheus range query failed: %s", e)
            return PrometheusQueryResult(
                success=False,
                data={"status": "error", "error": str(e), "data": {"result": []}},
                error=str(e),
            )
