"""Stations are compared with those that measure in the same way, and a window without stations stays what it is."""

from __future__ import annotations

from typing import Any

import pytest

from src.storage.metric_documents import by_station
from src.visualization.discovery import MetricInfo
from src.visualization.services.comparison import StationValues, compared, mark_different, values_by_station


def window(start: int, values: list[Any], stations: list[str | None]) -> dict[str, Any]:
    return {"window_start_unix": start, "window_end_unix": start + 60, "stations": by_station(values, stations)}


def test_a_window_is_summed_up_for_every_station() -> None:
    found = by_station([1.0, 5.0, 3.0, 9.0], ["a", "a", "b", None])

    assert found["a"] == {"count": 2, "numeric_count": 2, "sum": 6.0, "min": 1.0, "max": 5.0}
    assert found["b"]["sum"] == 3.0
    assert set(found) == {"a", "b"}


def test_names_are_counted_and_places_have_no_sum() -> None:
    found = by_station(["round", "oval", "round", {"x": 1, "y": 2}], ["a", "a", "a", "b"])

    assert found["a"]["tally"] == {"round": 2, "oval": 1}
    assert (found["b"]["count"], found["b"]["numeric_count"], found["b"]["min"]) == (1, 0, None)


def test_the_mean_of_a_station_weighs_every_value_the_same() -> None:
    (one,) = values_by_station([window(0, [1.0, 1.0, 1.0], ["a"] * 3), window(60, [5.0], ["a"])])

    assert (one.count, one.mean, one.min, one.max) == (4, 2.0, 1.0, 5.0)
    assert [step["avg"] for step in one.trend] == [1.0, 5.0]


@pytest.mark.parametrize(
    ("means", "different"),
    [
        ([10, 11, 9, 10.5, 30], ["4"]),
        ([10, 11, 9, 10.5, 12], []),
        ([10, 30, 11], []),  # Three are not enough to say who is right.
        ([10, 10, 10, 10, 10.01], []),
        ([10, 10, 10, 10, 14], ["4"]),
        ([0, 0, 0, 0, 0], []),
    ],
)
def test_a_station_far_from_the_others_is_marked(means: list[float], different: list[str]) -> None:
    stations = [StationValues(str(i), mean=float(mean)) for i, mean in enumerate(means)]

    mark_different(stations)

    assert [one.station for one in stations if one.differs] == different


def test_two_processors_with_the_same_metric_are_two_groups() -> None:
    windows = [window(0, [1.0], ["a"])]
    other = [window(0, [900.0], ["b"]), {"window_start_unix": 60, "window_end_unix": 120, "values": [3]}]

    first, second = compared(
        [(MetricInfo("sharpness", "camera", "1", 3), windows), (MetricInfo("sharpness", "scanner", "2", 3), other)]
    )

    assert [(one["processor_name"], one["middle"]) for one in (first, second)] == [("camera", 1.0), ("scanner", 900.0)]
    assert (first["without_station"], second["without_station"]) == (0, 1)
