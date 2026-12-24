"""The course of a metric: a few steps of equal length, however many windows there are."""

from __future__ import annotations

from typing import Any

import pytest

from src.visualization.course import course


def _window(minute: int, *values: float, length: int = 60) -> dict[str, Any]:
    start = minute * 60
    return {
        "start": start,
        "end": start + length,
        "sum": sum(values),
        "numbers": len(values),
        "min": min(values, default=None),
        "max": max(values, default=None),
    }


def test_each_window_is_a_step_when_there_are_few() -> None:
    steps = course([_window(0, 1, 3), _window(1, 5)])

    assert steps == [
        {"time": 60, "avg": 2, "min": 1, "max": 3},
        {"time": 120, "avg": 5, "min": 5, "max": 5},
    ]


def test_a_pause_stays_visible() -> None:
    steps = course([_window(0, 1), _window(3, 4)])

    assert [step["avg"] for step in steps] == [1, None, None, 4]
    assert [step["time"] for step in steps] == [60, 120, 180, 240]


def test_many_windows_are_joined_without_losing_a_value() -> None:
    windows = [_window(minute, minute, minute + 2) for minute in range(600)]

    steps = course(windows, most=60)

    assert len(steps) <= 60
    assert steps[0]["min"] == 0
    assert steps[-1]["max"] == 601
    assert steps[-1]["time"] >= windows[-1]["end"]


def test_the_mean_of_joined_windows_counts_every_value_once() -> None:
    steps = course([_window(0, 1, 1, 1), _window(1, 5)], most=1)

    assert steps == [{"time": 120, "avg": 2, "min": 1, "max": 5}]


@pytest.mark.parametrize("windows", [[], [_window(0)]])
def test_without_numbers_there_is_no_course(windows: list[dict[str, Any]]) -> None:
    assert course(windows) == []


def test_two_values_in_the_same_window_are_one_step() -> None:
    assert course([_window(5, 1), _window(5, 3)]) == [{"time": 360, "avg": 2, "min": 1, "max": 3}]


def test_a_window_without_times_is_left_out() -> None:
    assert course([{**_window(0, 1), "start": None}, _window(1, 2)]) == [{"time": 120, "avg": 2, "min": 2, "max": 2}]
