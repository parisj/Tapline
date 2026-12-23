"""Figures on the dashboard come from recorded results, or are unknown."""

from __future__ import annotations

import pytest

from src.visualization.services.pipeline_stats import PipelineStats
from src.visualization.services.prometheus_service import PrometheusQueryResult


class FakePrometheus:
    """Answers a query with the first rule whose text it contains."""

    def __init__(self, answers: dict[str, list] | None = None, *, reachable: bool = True) -> None:
        self.answers = answers or {}
        self.reachable = reachable

    def _answer(self, promql: str) -> PrometheusQueryResult:
        if not self.reachable:
            return PrometheusQueryResult(
                success=False, data={"status": "error", "data": {"result": []}}, error="refused"
            )
        is_range = promql.startswith("range ")
        rules = {text: rows for text, rows in self.answers.items() if text.startswith("range ") == is_range}
        result = next((rows for text, rows in rules.items() if text in promql), [])
        return PrometheusQueryResult(success=True, data={"status": "success", "data": {"result": result}})

    def query(self, promql: str) -> PrometheusQueryResult:
        return self._answer(promql)

    def query_range(self, promql: str, start: str, end: str, step: str = "60") -> PrometheusQueryResult:
        return self._answer(f"range {promql}")


def sample(value: float, **labels: str) -> dict:
    return {"metric": labels, "value": [0, str(value)]}


UP = {"(max(max_over_time(tapline_pipeline_up": [sample(1)]}


@pytest.mark.req("AC-UI-1.1")
def test_figures_are_unknown_when_prometheus_is_unreachable() -> None:
    overview = PipelineStats(FakePrometheus(reachable=False)).overview(3600, now=7200)

    assert overview["available"] is False
    assert overview["reason"] == "prometheus_unreachable"
    assert overview["completed"] is None
    assert overview["failed"] is None
    assert overview["success_rate"] is None
    assert overview["duration_ms"] is None
    assert overview["series"] == []


@pytest.mark.req("AC-UI-1.1")
def test_figures_are_unknown_when_the_pipeline_never_reported() -> None:
    overview = PipelineStats(FakePrometheus()).overview(3600, now=7200)

    assert overview["available"] is False
    assert overview["reason"] == "no_pipeline_data"
    assert overview["completed"] is None


def test_a_running_pipeline_without_tasks_reports_zero_and_no_rate() -> None:
    overview = PipelineStats(FakePrometheus(UP)).overview(3600, now=7200)

    assert overview["available"] is True
    assert overview["completed"] == 0
    assert overview["failed"] == 0
    assert overview["success_rate"] is None
    assert overview["duration_ms"] is None


@pytest.mark.req("AC-UI-1.3")
def test_overview_combines_completed_failed_and_duration() -> None:
    prometheus = FakePrometheus(
        {
            **UP,
            "tapline_tasks_completed_total": [sample(29.6)],
            "tapline_tasks_failed_total": [sample(10.2)],
            "tapline_task_duration_seconds_sum": [sample(6.0)],
            "tapline_task_duration_seconds_count": [sample(30)],
        },
    )

    overview = PipelineStats(prometheus).overview(3600, now=7200)

    assert overview["completed"] == 30
    assert overview["failed"] == 10
    assert overview["success_rate"] == pytest.approx(0.75)
    assert overview["duration_ms"] == pytest.approx(200.0)


def ranges(completed: list | None, failed: list | None) -> dict[str, list]:
    rows = {"completed": completed, "failed": failed}
    return UP | {
        f"range sum(((increase(tapline_tasks_{name}_total": [{"metric": {}, "values": values}] if values else []
        for name, values in rows.items()
    }


def test_series_is_tasks_per_minute() -> None:
    prometheus = FakePrometheus(ranges([[120, "4"], [240, "8"]], [[120, "0"], [240, "2"]]))

    series = PipelineStats(prometheus).overview(7200, now=7200)["series"]

    # 7200 s in 60 steps: 120 s per step, so 4 tasks in a step are 2 per minute.
    assert len(series) == 60
    assert series[:2] == [
        {"time": 120, "completed": 2.0, "failed": 0.0},
        {"time": 240, "completed": 4.0, "failed": 1.0},
    ]


def test_streams_share_the_time_axis_and_tell_idle_from_unknown() -> None:
    prometheus = FakePrometheus(
        {
            "range sum by (processor_name)": [{"metric": {"processor_name": "blob"}, "values": [[240, "8"]]}],
            **ranges([[120, "0"], [240, "8"]], [[120, "0"], [240, "0"]]),
        },
    )

    streams = PipelineStats(prometheus).overview(7200, now=7200)["streams"]

    assert streams["blob"][:3] == [0.0, 4.0, None]  # idle, 8 tasks in 2 minutes, nobody reported


def test_failures_are_kept_per_processor() -> None:
    failed = [{"metric": {"processor_name": "edge"}, "values": [[240, "2"]]}]
    by_processor = "range sum by (processor_name) (((increase(tapline_tasks_failed_total"
    prometheus = FakePrometheus({by_processor: failed, **ranges([[120, "0"], [240, "8"]], [[120, "0"], [240, "2"]])})

    overview = PipelineStats(prometheus).overview(7200, now=7200)

    assert overview["step"] == 120
    assert overview["failures"]["edge"][:3] == [0.0, 1.0, None]


@pytest.mark.req("AC-UI-1.1")
def test_steps_without_a_report_are_unknown_in_the_series() -> None:
    prometheus = FakePrometheus(ranges([[120, "4"], [360, "4"]], None))

    series = PipelineStats(prometheus).overview(7200, now=7200)["series"]

    assert [point["completed"] for point in series[:3]] == [2.0, None, 2.0]
    assert {point["failed"] for point in series} == {None}


@pytest.mark.req("AC-UI-1.3")
def test_processor_figures_are_kept_apart() -> None:
    prometheus = FakePrometheus(
        {
            **UP,
            "tapline_tasks_completed_total": [sample(9, processor_name="blob"), sample(5, processor_name="edge")],
            "tapline_tasks_failed_total": [sample(1, processor_name="blob")],
            "tapline_task_duration_seconds_sum": [sample(0.9, processor_name="blob")],
            "tapline_task_duration_seconds_count": [sample(9, processor_name="blob")],
        },
    )

    stats = PipelineStats(prometheus).by_processor(3600)

    assert stats is not None
    assert stats["blob"].completed == 9
    assert stats["blob"].failed == 1
    assert stats["blob"].success_rate == pytest.approx(0.9)
    assert stats["blob"].duration_ms == pytest.approx(100.0)
    assert stats["edge"].success_rate == pytest.approx(1.0)
    assert stats["edge"].duration_ms is None


@pytest.mark.req("AC-UI-1.1")
def test_processor_figures_are_unknown_without_prometheus() -> None:
    assert PipelineStats(FakePrometheus(reachable=False)).by_processor(3600) is None


def test_not_a_number_is_unknown() -> None:
    prometheus = FakePrometheus({**UP, "tapline_tasks_completed_total": [sample(float("nan"))]})

    assert PipelineStats(prometheus).overview(3600, now=7200)["completed"] is None
