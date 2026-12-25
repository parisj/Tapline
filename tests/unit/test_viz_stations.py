"""One answer about the whole facility: every station, what is wrong, and whether the machine keeps up."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.setup.review import Folder
from src.visualization.services.pipeline_stats import Load, PipelineStats, StationCourses
from src.visualization.services.stations import StationService, place_of
from tests.unit.test_viz_pipeline_stats import UP, FakePrometheus

NOW = 1_000_000.0
FOLDERS = [
    Folder("a", "input/weld/seam_1", "edges", "1.0.0"),
    Folder("b", "input/weld/seam_2", "edges", "1.0.0"),
    Folder("c", "copies/c", "edges", "1.0.0", client="press", remote_path="/data/out"),
]


def courses(completed: dict[str, list[int]], failed: dict[str, list[int]] | None = None) -> StationCourses:
    steps = len(next(iter(completed.values())))
    times = [NOW - (steps - 1 - i) * 120 for i in range(steps)]
    return StationCourses(times, completed, failed or {}, [True] * steps)


def service(
    found: StationCourses | None,
    *,
    load: Load | None = None,
    clients: dict[str, bool] | None = None,
    files: tuple = (),
    newest: dict | None = None,
) -> StationService:
    stats = MagicMock()
    stats.by_station.return_value = found
    stats.load.return_value = load or Load(0, 1, 8)
    history = MagicMock()
    history.find.return_value = SimpleNamespace(files=list(files))
    history.newest_by_folder.return_value = newest or {}
    return StationService(stats, lambda: FOLDERS, lambda: clients or {}, lambda: history, clock=lambda: NOW)


@pytest.mark.parametrize(
    ("folder", "name", "group"),
    [
        (Folder("x", "input/x", "p"), "x", None),
        (Folder("x", "input/hall/x_1", "p"), "x_1", "hall"),
        (Folder("x", "copies/x", "p", client="press", remote_path="/data/out"), "out", "press"),
    ],
)
def test_a_station_is_called_and_grouped_by_its_folder(folder: Folder, name: str, group: str | None) -> None:
    assert (place_of(folder).name, place_of(folder).group) == (name, group)


def test_every_station_has_its_own_files() -> None:
    answer = service(courses({"a": [1] * 60, "b": [2] * 60}, {"b": [0] * 60})).describe(3600)

    found = {station["key"]: (station["files"], station["state"]) for station in answer["stations"]}
    assert found == {"a": (60, "well"), "b": (120, "well"), "c": (0, "idle")}


def test_nothing_is_claimed_when_nobody_knows() -> None:
    answer = service(None, load=Load(None, None, None)).describe(3600)

    assert answer["available"] is False
    assert {(station["files"], station["state"]) for station in answer["stations"]} == {(None, "unknown")}
    assert answer["attention"] == []
    assert answer["load"]["per_minute"] is None


def test_a_failing_station_says_why_and_shows_the_newest_file() -> None:
    files = (
        {"folder": "b", "error": "too dark", "name": "9.jpg"},
        {"folder": "a", "error": "too dark", "name": "8.jpg"},
        {"folder": "a", "error": "no label", "name": "7.jpg"},
        {"folder": "a", "error": "no label", "name": "6.jpg"},
    )
    answer = service(courses({"a": [1] * 60}, {"a": [0] * 55 + [1] * 5}), files=files).describe(3600)

    (trouble,) = answer["attention"]
    assert (trouble["name"], trouble["group"], trouble["failed"], trouble["files"]) == ("seam_1", "weld", 5, 10)
    assert trouble["reason"] == "no label"
    assert trouble["file"]["name"] == "8.jpg"


def test_a_silent_station_shows_the_last_file_that_came() -> None:
    last = {"folder": "a", "name": "1.jpg", "at": "2026-01-01"}

    answer = service(courses({"a": [1] * 40 + [0] * 20}), newest={"a": last}).describe(3600)

    assert (answer["attention"][0]["kind"], answer["attention"][0]["file"]) == ("silent", last)
    assert [station["newest"] for station in answer["stations"]] == [last, None, None]


def test_how_long_a_station_stood_still_is_added_up() -> None:
    stopped = [1] * 20 + [0] * 15 + [1] * 25

    answer = service(courses({"a": stopped, "b": [1] * 60})).describe(3600)

    start = NOW - 59 * 120
    (one,) = answer["episodes"]
    assert (one["line"], one["station"], one["kind"]) == ("weld", "a", "silent")
    assert (one["since"], one["until"]) == (start + 19 * 120, start + 34 * 120)
    assert [station["still"] for station in answer["stations"]] == [15 * 120 - (NOW - 3600 - one["since"]), 0, 0]


def test_the_reasons_of_a_station_are_counted() -> None:
    files = tuple({"folder": "a", "error": error, "name": name} for error, name in (("x", "3"), ("y", "2"), ("y", "1")))

    station = service(courses({"a": [1] * 60}), files=files).describe(3600)["stations"][0]

    assert station["reasons"] == [("y", 2), ("x", 1)]
    assert [file["name"] for file in station["newest_failed"]] == ["3", "2", "1"]


def test_how_much_is_usual_does_not_follow_a_single_rush() -> None:
    answer = service(courses({"a": [2] * 55 + [40] * 5})).describe(3600)

    assert (answer["load"]["per_minute"], answer["load"]["usually"]) == (20.0, 1.0)


def test_the_facility_is_still_seen_when_the_storage_is_away() -> None:
    history = MagicMock()
    history.newest_by_folder.side_effect = history.find.side_effect = ConnectionError
    stats = MagicMock()
    stats.by_station.return_value = courses({"a": [1] * 60}, {"a": [0] * 55 + [1] * 5})
    stats.load.return_value = Load(0, 1, 8)

    answer = StationService(stats, lambda: FOLDERS, dict, lambda: history, clock=lambda: NOW).describe(3600)

    (trouble,) = answer["attention"]
    assert (trouble["kind"], trouble["reason"], trouble["file"]) == ("failing", None, None)


def test_a_device_that_cannot_be_reached_is_said_once() -> None:
    answer = service(courses({"c": [1] * 40 + [0] * 20}), clients={"press": False}).describe(3600)

    assert [(one["kind"], one["name"], one["since"]) for one in answer["attention"]] == [("unreachable", "press", None)]


@pytest.mark.parametrize(("waiting", "minutes"), [(0, None), (8, None), (30, 15.0)])
def test_the_machine_falls_behind_when_minutes_of_work_wait(waiting: int, minutes: float | None) -> None:
    answer = service(courses({"a": [4] * 60}), load=Load(waiting, 8, 8)).describe(3600)

    assert answer["load"]["per_minute"] == 2.0
    assert answer["load"]["behind_minutes"] == minutes


def test_many_screens_ask_prometheus_once() -> None:
    asked = service(courses({"a": [1] * 60}))

    assert asked.describe(3600) is asked.describe(3600)


def test_files_per_step_come_by_folder_and_a_step_nobody_reported_on_is_unknown() -> None:
    def row(labels: dict[str, str], *values: tuple[int, int]) -> dict:
        return {"metric": labels, "values": [[at, str(value)] for at, value in values]}

    prometheus = FakePrometheus(
        {
            **UP,
            "range 0 * (max(": [row({}, (60, 0), (180, 0))],
            "range sum by (directory_key)": [
                row({"directory_key": "a"}, (60, 2)),
                row({}, (60, 7)),  # from before the update, when nobody said which folder it was
            ],
        }
    )

    found = PipelineStats(prometheus).by_station(180, 60, now=180)

    assert found is not None
    assert found.completed == {"a": [2, None, 0]}
    assert found.was_up == [True, False, True]


def test_the_load_is_unknown_without_an_answer() -> None:
    assert PipelineStats(FakePrometheus(reachable=False)).load() == Load(None, None, None)
