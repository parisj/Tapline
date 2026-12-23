"""Asks every service the pipeline depends on whether it is up."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from confluent_kafka.admin import AdminClient

from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from minio import Minio

    from src.visualization.services.prometheus_service import PrometheusService

logger = get_logger(__name__)

_TIMEOUT_SECONDS = 3


class ServiceState(StrEnum):
    """What is known about a service."""

    UP = "up"
    DOWN = "down"
    UNKNOWN = "unknown"


CheckResult = tuple[ServiceState, str]


@dataclass(frozen=True)
class ServiceCheck:
    """How to ask one service, and where its own interface is."""

    name: str
    ask: Callable[[], CheckResult]
    url: str | None = None


@dataclass(frozen=True)
class ServiceStatus:
    """The answer of one service."""

    name: str
    state: str
    detail: str
    url: str | None


class StatusService:
    """Runs all checks at the same time."""

    def __init__(self, checks: Sequence[ServiceCheck]) -> None:
        self._checks = tuple(checks)

    def check_all(self) -> list[ServiceStatus]:
        """Ask every service and return the answers in the configured order."""
        with ThreadPoolExecutor(max_workers=max(1, len(self._checks))) as pool:
            return list(pool.map(self._run, self._checks))

    @staticmethod
    def _run(check: ServiceCheck) -> ServiceStatus:
        try:
            state, detail = check.ask()
        except Exception as error:  # Any failure to answer means the service is not usable.
            logger.warning("Service check failed: %s: %s", check.name, error)
            state, detail = ServiceState.DOWN, "Not reachable"
        return ServiceStatus(check.name, state.value, detail, check.url)


def check_pipeline(prometheus: PrometheusService) -> CheckResult:
    """Read the heartbeat metric of the pipeline process."""
    result = prometheus.query("max(tapline_pipeline_up)")
    if not result.success or result.data.get("status") != "success":
        return ServiceState.UNKNOWN, "Prometheus does not answer"
    rows = result.data["data"]["result"]
    if not rows:
        return ServiceState.DOWN, "Not reporting"
    running = float(rows[0]["value"][1]) == 1.0
    return (ServiceState.UP, "Running") if running else (ServiceState.DOWN, "Stopped")


def check_prometheus(prometheus: PrometheusService) -> CheckResult:
    """Ask the health endpoint of Prometheus."""
    return (ServiceState.UP, "Healthy") if prometheus.is_healthy() else (ServiceState.DOWN, "Not reachable")


def check_minio(client: Minio) -> CheckResult:
    """List the buckets, which needs a working connection and valid credentials."""
    return ServiceState.UP, _plural(len(client.list_buckets()), "bucket")


def check_kafka(bootstrap_servers: str, security: dict[str, Any]) -> CheckResult:
    """Fetch the cluster metadata from a broker."""
    admin = AdminClient(
        {**security, "bootstrap.servers": bootstrap_servers, "socket.timeout.ms": _TIMEOUT_SECONDS * 1000},
    )
    metadata = admin.list_topics(timeout=_TIMEOUT_SECONDS)
    topics = [name for name in metadata.topics if not name.startswith("_")]
    return ServiceState.UP, f"{_plural(len(metadata.brokers), 'broker')}, {_plural(len(topics), 'topic')}"


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"
