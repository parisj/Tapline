"""The state of a service comes from asking that service."""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest

from src.visualization.services.prometheus_service import PrometheusQueryResult
from src.visualization.services.status_service import (
    ServiceCheck,
    ServiceState,
    StatusService,
    check_kafka,
    check_minio,
    check_pipeline,
    check_prometheus,
)


def prometheus(rows: list | None) -> MagicMock:
    service = MagicMock()
    service.is_healthy.return_value = rows is not None
    service.query.return_value = PrometheusQueryResult(
        success=rows is not None,
        data={"status": "success" if rows is not None else "error", "data": {"result": rows or []}},
    )
    return service


@pytest.mark.req("AC-UI-1.2")
def test_each_service_is_asked_itself() -> None:
    service = StatusService(
        [
            ServiceCheck("Kafka", lambda: (ServiceState.UP, "3 topics")),
            ServiceCheck("Prometheus", lambda: (ServiceState.DOWN, "Not reachable"), url="http://localhost:9091"),
        ],
    )

    kafka, prom = service.check_all()

    assert (kafka.name, kafka.state, kafka.detail, kafka.url) == ("Kafka", "up", "3 topics", None)
    assert (prom.name, prom.state, prom.url) == ("Prometheus", "down", "http://localhost:9091")


@pytest.mark.req("AC-UI-1.2")
def test_a_failing_check_means_down_and_does_not_hide_the_others() -> None:
    def broken() -> tuple[ServiceState, str]:
        raise ConnectionError

    first, second = StatusService(
        [ServiceCheck("A", broken), ServiceCheck("B", lambda: (ServiceState.UP, ""))]
    ).check_all()

    assert first.state == "down"
    assert first.detail == "Not reachable"
    assert second.state == "up"


def test_checks_run_at_the_same_time() -> None:
    def slow() -> tuple[ServiceState, str]:
        time.sleep(0.1)
        return ServiceState.UP, ""

    started = time.perf_counter()
    StatusService([ServiceCheck(str(n), slow) for n in range(4)]).check_all()

    assert time.perf_counter() - started < 0.3


@pytest.mark.req("AC-UI-1.2")
def test_pipeline_state_follows_its_own_metric() -> None:
    assert check_pipeline(prometheus([{"value": [0, "1"]}]))[0] == "up"
    assert check_pipeline(prometheus([{"value": [0, "0"]}]))[0] == "down"
    assert check_pipeline(prometheus([])) == ("down", "Not reporting")


def test_pipeline_state_ignores_other_processes_with_the_same_metric() -> None:
    """The aggregator exports the gauge too, and leaves it at 0."""
    service = prometheus([{"value": [0, "1"]}])

    check_pipeline(service)

    service.query.assert_called_once_with("max(tapline_pipeline_up)")


@pytest.mark.req("AC-UI-1.1")
def test_pipeline_state_is_unknown_without_prometheus() -> None:
    assert check_pipeline(prometheus(None))[0] == "unknown"


def test_prometheus_state() -> None:
    assert check_prometheus(prometheus([]))[0] == "up"
    assert check_prometheus(prometheus(None))[0] == "down"


def test_minio_is_asked_with_a_request() -> None:
    client = MagicMock()
    client.list_buckets.return_value = [1, 2]

    assert check_minio(client) == ("up", "2 buckets")


def test_kafka_reports_brokers_and_topics() -> None:
    metadata = MagicMock(brokers={1: None}, topics={"tapline.tasks": None, "tapline.metrics": None, "__offsets": None})
    with patch("src.visualization.services.status_service.AdminClient") as admin:
        admin.return_value.list_topics.return_value = metadata

        assert check_kafka("broker:9093", {"security.protocol": "SSL"}) == ("up", "1 broker, 2 topics")

    assert admin.call_args.args[0]["bootstrap.servers"] == "broker:9093"
    assert admin.call_args.args[0]["security.protocol"] == "SSL"
