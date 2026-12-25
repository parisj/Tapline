"""Stations are compared with those that measure in the same way, and a window without folders stays what it is."""

from __future__ import annotations

from typing import Any

import pytest

from src.storage.metric_documents import by_folder
from src.visualization.discovery import MetricInfo
from src.visualization.services.comparison import FolderValues, compared, mark_different, values_by_folder


def window(start: int, values: list[Any], folders: list[str | None]) -> dict[str, Any]:
    return {"window_start_unix": start, "window_end_unix": start + 60, "folders": by_folder(values, folders)}


def test_a_window_is_summed_up_for_every_station() -> None:
    found = by_folder([1.0, 5.0, 3.0, 9.0], ["a", "a", "b", None])

    assert found["a"] == {"count": 2, "numeric_count": 2, "sum": 6.0, "min": 1.0, "max": 5.0}
    assert found["b"]["sum"] == 3.0
    assert set(found) == {"a", "b"}


def test_names_are_counted_and_places_have_no_sum() -> None:
    found = by_folder(["round", "oval", "round", {"x": 1, "y": 2}], ["a", "a", "a", "b"])

    assert found["a"]["tally"] == {"round": 2, "oval": 1}
    assert (found["b"]["count"], found["b"]["numeric_count"], found["b"]["min"]) == (1, 0, None)


def test_the_mean_of_a_station_weighs_every_value_the_same() -> None:
    (one,) = values_by_folder([window(0, [1.0, 1.0, 1.0], ["a"] * 3), window(60, [5.0], ["a"])])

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
    folders = [FolderValues(str(i), mean=float(mean)) for i, mean in enumerate(means)]

    mark_different(folders)

    assert [one.folder for one in folders if one.differs] == different


def test_two_processors_with_the_same_metric_are_two_groups() -> None:
    windows = [window(0, [1.0], ["a"])]
    other = [window(0, [900.0], ["b"]), {"window_start_unix": 60, "window_end_unix": 120, "values": [3]}]

    first, second = compared(
        [(MetricInfo("sharpness", "camera", "1", 3), windows), (MetricInfo("sharpness", "scanner", "2", 3), other)]
    )

    assert [(one["processor_name"], one["middle"]) for one in (first, second)] == [("camera", 1.0), ("scanner", 900.0)]
    assert (first["without_folder"], second["without_folder"]) == (0, 1)
