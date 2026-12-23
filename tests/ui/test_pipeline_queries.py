"""The task counts, evaluated by Prometheus itself."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from src.visualization.services.pipeline_stats import _was_up, count_in_window

if TYPE_CHECKING:
    from pathlib import Path

PROMTOOL = shutil.which("promtool")
pytestmark = pytest.mark.skipif(PROMTOOL is None and "CI" not in os.environ, reason="promtool is not installed")

LABELS = '{instance="a",job="tapline"}'
OLD = 10**6

# Four samples per minute for 90 minutes, and the question is about the last 60.
# Notation of promtool: start+stepxN, _xN for no sample, stale for a failed scrape. The test clock starts at 0.
UP = "1x360"
RUNNING_FOR_LONG = "-86400x360"


@pytest.mark.parametrize(
    ("counter", "up", "started", "expected"),
    [
        pytest.param(f"{OLD}+1x360", UP, RUNNING_FOR_LONG, 240, id="steady growth"),
        pytest.param("_x319 1x40", UP, RUNNING_FOR_LONG, 1, id="first failure"),
        pytest.param("_x319 20+2x40", UP, RUNNING_FOR_LONG, 100, id="new series that grows"),
        pytest.param("_x239 4+1x120", "_x239 1x120", "_x239 3580x120", 124, id="pipeline started in the window"),
        pytest.param(f"_x239 {OLD}+2x120", "_x239 1x120", "_x239 -86400x120", 240, id="Prometheus started later"),
        pytest.param(
            f"{OLD}+0x118 stale _x2 {OLD}+0x240",
            "1x118 stale _x2 1x240",
            "-86400x118 stale _x2 -86400x240",
            0,
            id="missed scrapes when the window began",
        ),
        pytest.param(
            "_x319 1x40",
            "1x118 stale _x2 1x240",
            "-86400x118 stale _x2 -86400x240",
            1,
            id="first failure after a gap when the window began",
        ),
        pytest.param(
            "_x339 1x20", "_x239 1x120", "_x239 -86400x120", 1, id="first failure soon after Prometheus started"
        ),
        pytest.param(
            "_x239 500+0x80 500+0x40",
            "_x239 1x120",
            "_x239 -86400x79 4800x40",
            0,
            id="old failures, a restart, and a young Prometheus",
        ),
        pytest.param("_x259 1x6 stale", "_x255 1x10 stale", "_x255 3820x10 stale", 1, id="failure in a short run"),
        pytest.param("7+1x239 0+1x120", UP, RUNNING_FOR_LONG, 240, id="restart sets the counter to 0"),
    ],
)
def test_count_in_the_last_hour(tmp_path: Path, counter: str, up: str, started: str, expected: int) -> None:
    series = {"tasks_total": counter, "tapline_pipeline_up": up, "process_start_time_seconds": started}
    # increase() extrapolates to the edges of the window, which is worth a sample or two.
    error = f"abs(sum({count_in_window('tasks_total', 3600)}) - {expected})"

    evaluate(tmp_path, series, f"{error} <= bool {0.03 * expected}", [{"labels": "{}", "value": 1}])


def every_five_minutes() -> str:
    """The counter of a folder that gets one file every 5 minutes, between two scrapes of different minutes."""
    return " ".join(f"{files}x19" for files in range(100, 119))


@pytest.mark.parametrize(
    ("counter", "expected"),
    [
        pytest.param(every_five_minutes(), 12, id="few files"),
        pytest.param("5x243 6x116", 1, id="one failure between two steps"),
        pytest.param("_x319 1x40", 1, id="first failure"),
        pytest.param("7+1x360", 240, id="steady growth"),
    ],
)
def test_the_bars_add_up_to_the_figure(tmp_path: Path, counter: str, expected: int) -> None:
    series = {"tasks_total": counter, "tapline_pipeline_up": UP, "process_start_time_seconds": RUNNING_FOR_LONG}
    bars = f"sum(sum_over_time(({count_in_window('tasks_total', 60)})[3599s:60s]))"
    figure = f"sum({count_in_window('tasks_total', 3600)})"

    evaluate(tmp_path, series, f"{bars} == bool {expected}", [{"labels": "{}", "value": 1}])
    evaluate(tmp_path, series, f"{figure} == bool {expected}", [{"labels": "{}", "value": 1}])


@pytest.mark.parametrize(("up", "samples"), [("1x360", [{"labels": "{}", "value": 1}]), ("0x360", [])])
def test_the_heartbeat_of_the_aggregator_is_not_the_pipeline(tmp_path: Path, up: str, samples: list) -> None:
    """The aggregator exports the metric as well, and leaves it at 0."""
    evaluate(tmp_path, {"tapline_pipeline_up": up}, _was_up(3600), samples)


def evaluate(tmp_path: Path, series: dict[str, str], expression: str, expected: list) -> None:
    test = {
        "evaluation_interval": "15s",
        "tests": [
            {
                "interval": "15s",
                "input_series": [{"series": f"{name}{LABELS}", "values": values} for name, values in series.items()],
                "promql_expr_test": [{"expr": expression, "eval_time": "90m", "exp_samples": expected}],
            },
        ],
    }
    path = tmp_path / "test.yml"
    path.write_text(json.dumps(test))  # JSON is valid YAML.

    result = subprocess.run([str(PROMTOOL), "test", "rules", str(path)], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stdout + result.stderr
