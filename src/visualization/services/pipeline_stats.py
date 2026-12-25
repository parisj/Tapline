"""Pipeline figures for the dashboard, read from Prometheus.

Every figure is either measured or ``None``. ``None`` means unknown and must never be shown as zero.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from src.visualization.services.prometheus_service import PrometheusQueryResult

_HEARTBEAT = "tapline_pipeline_up"
_COMPLETED = "tapline_tasks_completed_total"
_FAILED = "tapline_tasks_failed_total"
_DURATION_SUM = "tapline_task_duration_seconds_sum"
_DURATION_COUNT = "tapline_task_duration_seconds_count"

_SERIES_STEPS = 60
_MIN_STEP_SECONDS = 60


# Tasks this run of the pipeline created and has not finished, as in observability/alerts.yml.
_WAITING = (
    "sum(tapline_tasks_created_total)"
    " - (sum(tapline_tasks_completed_total) or 0 * sum(tapline_tasks_created_total))"
    " - (sum(tapline_tasks_failed_total) or 0 * sum(tapline_tasks_created_total))"
)

_BEFORE = 600  # seconds; what waited then and still does, while nothing was finished, is stuck
_WAITED = _WAITING.replace("_total)", f"_total offset {_BEFORE}s)")

Point = dict[str, float | None]
Streams = dict[str, list[float | None]]


class Prometheus(Protocol):
    """The part of the Prometheus service this module needs."""

    def query(self, promql: str) -> PrometheusQueryResult: ...

    def query_range(self, promql: str, start: str, end: str, step: str = "60") -> PrometheusQueryResult: ...


@dataclass(frozen=True)
class ProcessorStats:
    """Recorded results of one processor."""

    completed: int | None
    failed: int | None
    duration_ms: float | None

    @property
    def success_rate(self) -> float | None:
        """Share of finished tasks that completed, or None when nothing finished."""
        return _success_rate(self.completed, self.failed)


@dataclass(frozen=True)
class FolderCourses:
    """Files per step of every folder that finished one. A step nobody reported on is None."""

    times: list[float]
    completed: dict[str, list[int | None]]
    failed: dict[str, list[int | None]]
    was_up: list[bool]


@dataclass(frozen=True)
class Load:
    """How busy the machine is that does the work. None: unknown."""

    waiting: int | None
    busy: int | None
    workers: int | None
    waited: int | None = None  # how many waited ten minutes ago


def count_in_window(metric: str, seconds: int) -> str:
    """PromQL for how much a counter grew in the window, per series.

    The answer is the difference between the last value in the window and the last one before it. Windows that follow
    each other therefore add up to the window that spans them. ``increase`` does not: it only compares samples inside
    the window, so a file finished between two windows would be in neither.

    Without a value before the window there is no difference. Then ``increase`` counts, and the value the series is
    born with is added: a counter with an ``error_type`` label is born with its first failure. A series is born in the
    window when it is first seen after the heartbeat of the same process, or while that process started in the window.
    One as old as the heartbeat was only missed by Prometheus, and its first value holds an unknown amount of history.
    ``increase`` also counts when the counter was reset, because it knows how to deal with that.
    """
    step = max(15, seconds // 240)
    difference = f"((last_over_time({metric}[{seconds}s]) - {metric} offset {seconds}s) >= 0)"
    exact = f"({difference} unless resets({metric}[{seconds}s]) > 0)"
    grown = f"increase({metric}[{seconds}s])"
    first = f"(min_over_time({metric}[{seconds}s]) unless {metric} offset {seconds}s)"
    seen = f"min_over_time(timestamp({metric})[{seconds}s:{step}s])"
    up = f"min_over_time(timestamp({_HEARTBEAT})[{seconds}s:{step}s])"
    younger = f"{seen} > on (instance, job) group_left () {up}"
    began = f"min_over_time(process_start_time_seconds[{seconds}s]) > time() - {seconds}"
    started = f"on (instance, job) ({began})"
    born = f"(({first} and {younger}) or ({first} and {started}))"
    # With a single sample in the window there is no increase yet, only the first value.
    return f"({exact} or ({grown} + {born}) or {born} or {grown})"


def _was_up(seconds: int) -> str:
    """PromQL with a result only if the pipeline ran in the window. The aggregator exports the heartbeat too, as 0."""
    return f"(max(max_over_time({_HEARTBEAT}[{seconds}s])) > 0)"


class PipelineStats:
    """Answers how many tasks ran, how many failed and how long they took."""

    def __init__(self, prometheus: Prometheus) -> None:
        self._prometheus = prometheus

    def overview(self, seconds: int, now: float | None = None) -> dict[str, Any]:
        """Return the figures and the time series for the last ``seconds``."""
        reason = self._reason_for_no_data(seconds)
        stats = ProcessorStats(None, None, None)
        series: list[Point] = []
        step = max(_MIN_STEP_SECONDS, seconds // _SERIES_STEPS)
        streams: Streams = {}
        failures: Streams = {}
        processors = None
        if reason is None:
            stats = self._total(seconds)
            processors = self._by_processor(seconds)
            series, streams, failures = self._series(seconds, step, time.time() if now is None else now)
        return {
            "available": reason is None,
            "reason": reason,
            "completed": stats.completed,
            "failed": stats.failed,
            "success_rate": stats.success_rate,
            "duration_ms": stats.duration_ms,
            "series": series,
            "step": step,
            "streams": streams,
            "failures": failures,
            "processors": processors,
        }

    def by_processor(self, seconds: int) -> dict[str, ProcessorStats] | None:
        """Return the figures per processor name, or None when they are unknown."""
        return None if self._reason_for_no_data(seconds) else self._by_processor(seconds)

    def by_folder(self, seconds: int, step: int, now: float | None = None) -> FolderCourses | None:
        """Return how many files every watched folder finished per step, or None when that is unknown.

        One question that is not answered makes all of it unknown: without the failures every folder would look well.
        """
        if self._reason_for_no_data(seconds):
            return None
        end = int(time.time() if now is None else now)
        times = range(end - seconds + step, end + 1, step)
        questions = (
            (f"0 * {_was_up(step)}", ""),
            *(
                (f"sum by (directory_key) ({count_in_window(metric, step)})", "directory_key")
                for metric in (_COMPLETED, _FAILED)
            ),
        )
        answers = [self._answered(promql, times, label) for promql, label in questions]
        if None in answers:
            return None
        reported, completed, failed = (answer or {} for answer in answers)
        up = reported.get("", {})

        def courses(found: dict[str, dict[float, float]]) -> dict[str, list[int | None]]:
            return {
                key: [round(values.get(at, 0.0)) if at in up or at in values else None for at in times]
                for key, values in found.items()
                if key  # A pipeline from before the update does not say which folder it was.
            }

        return FolderCourses(
            [float(at) for at in times], courses(completed), courses(failed), [at in up for at in times]
        )

    def load(self) -> Load:
        """Return what waits and how many workers are busy, right now."""
        waiting, busy, workers, waited = (
            self._now(promql)
            for promql in (_WAITING, "sum(tapline_workers_active)", "max(tapline_worker_pool_size)", _WAITED)
        )
        return Load(None if waiting is None else max(0, waiting), busy, workers, waited)

    def _now(self, promql: str) -> int | None:
        rows = self._rows(self._prometheus.query(promql))
        return _whole(_number(rows[0]["value"][1])) if rows else None

    def _by_processor(self, seconds: int) -> dict[str, ProcessorStats] | None:
        completed, failed, duration_sum, duration_count = (
            self._grouped(metric, seconds) for metric in (_COMPLETED, _FAILED, _DURATION_SUM, _DURATION_COUNT)
        )
        if completed is None or failed is None or duration_sum is None or duration_count is None:
            return None
        return {
            name: ProcessorStats(
                completed=_whole(completed.get(name, 0.0)),
                failed=_whole(failed.get(name, 0.0)),
                duration_ms=_mean_ms(duration_sum.get(name), duration_count.get(name)),
            )
            for name in completed.keys() | failed.keys()
        }

    def _reason_for_no_data(self, seconds: int) -> str | None:
        rows = self._rows(self._prometheus.query(_was_up(seconds)))
        if rows is None:
            return "prometheus_unreachable"
        return None if rows else "no_pipeline_data"

    def _total(self, seconds: int) -> ProcessorStats:
        return ProcessorStats(
            completed=_whole(self._sum(_COMPLETED, seconds, empty=0.0)),
            failed=_whole(self._sum(_FAILED, seconds, empty=0.0)),
            duration_ms=_mean_ms(self._sum(_DURATION_SUM, seconds), self._sum(_DURATION_COUNT, seconds)),
        )

    def _sum(self, metric: str, seconds: int, empty: float | None = None) -> float | None:
        rows = self._rows(self._prometheus.query(f"sum({count_in_window(metric, seconds)})"))
        if rows is None:
            return None
        return _number(rows[0]["value"][1]) if rows else empty

    def _grouped(self, metric: str, seconds: int) -> dict[str, float | None] | None:
        promql = f"sum by (processor_name) ({count_in_window(metric, seconds)})"
        rows = self._rows(self._prometheus.query(promql))
        if rows is None:
            return None
        return {row["metric"].get("processor_name", "unknown"): _number(row["value"][1]) for row in rows}

    def _series(self, seconds: int, step: int, now: float) -> tuple[list[Point], Streams, Streams]:
        """Return tasks per minute for every step: in total, and completed and failed per processor.

        A step nobody reported on is None and not zero.
        """
        # Each point stands for the step that ends there, so the points cover exactly the range of the figures.
        times = range(int(now) - seconds + step, int(now) + 1, step)
        reporting = f"0 * {_was_up(step)}"
        completed = self._per_minute(f"sum({count_in_window(_COMPLETED, step)}) or {reporting}", times).get("", {})
        failed = self._per_minute(f"sum({count_in_window(_FAILED, step)}) or {reporting}", times).get("", {})
        points: list[Point] = [{"time": at, "completed": completed.get(at), "failed": failed.get(at)} for at in times]

        def by_processor(metric: str, reported: dict[float, float]) -> Streams:
            rows = self._per_minute(f"sum by (processor_name) ({count_in_window(metric, step)})", times)
            # A processor without a value at a step did nothing there, provided the pipeline reported at all.
            return {
                name: [values.get(at, 0.0 if at in reported else None) for at in times] for name, values in rows.items()
            }

        return points, by_processor(_COMPLETED, completed), by_processor(_FAILED, failed)

    def _per_minute(self, promql: str, times: range) -> dict[str, dict[float, float]]:
        """Evaluate the query at every step and return the results by processor name."""
        found = self._per_step(promql, times, "processor_name")
        return {name: {at: value * 60 / times.step for at, value in row.items()} for name, row in found.items()}

    def _per_step(self, promql: str, times: range, label: str) -> dict[str, dict[float, float]]:
        """Evaluate the query at every step and return the results by the label."""
        return self._answered(promql, times, label) or {}

    def _answered(self, promql: str, times: range, label: str) -> dict[str, dict[float, float]] | None:
        """Do the same, and return None when there is no answer."""
        rows = self._rows(self._prometheus.query_range(promql, str(times[0]), str(times[-1]), str(times.step)))
        if rows is None:
            return None
        return {
            row["metric"].get(label, ""): {
                at: number for at, value in row["values"] if (number := _number(value)) is not None
            }
            for row in rows
        }

    @staticmethod
    def _rows(result: PrometheusQueryResult) -> list[dict[str, Any]] | None:
        if not result.success or result.data.get("status") != "success":
            return None
        rows: list[dict[str, Any]] = result.data["data"]["result"]
        return rows


def _number(text: str) -> float | None:
    value = float(text)
    return value if math.isfinite(value) else None


def _whole(value: float | None) -> int | None:
    return None if value is None else round(value)


def _mean_ms(total_seconds: float | None, count: float | None) -> float | None:
    if total_seconds is None or not count:
        return None
    return total_seconds / count * 1000


def _success_rate(completed: int | None, failed: int | None) -> float | None:
    if completed is None or failed is None or completed + failed == 0:
        return None
    return completed / (completed + failed)
