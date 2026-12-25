"""One answer about everything that is measured: what is usual, what is wrong, and whether the machine keeps up."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from src.setup.review import Folder
from src.visualization.discovery import MetricInfo
from src.visualization.services.pipeline_stats import FolderCourses, Load, PipelineStats
from src.visualization.services.signals import SignalService, place_of
from tests.unit.test_viz_pipeline_stats import UP, FakePrometheus

NOW = 1_000_020.0
END = int(NOW) // 60  # minutes
FOLDERS = [
    Folder("a", "input/weld/seam_1", "edges", "1.0.0"),
    Folder("b", "input/weld/seam_2", "edges", "1.0.0"),
    Folder("c", "copies/c", "edges", "1.0.0", client="press", remote_path="/data/out"),
]


def courses(completed: dict[str, list[int]], failed: dict[str, list[int]] | None = None) -> FolderCourses:
    steps = len(next(iter(completed.values())))
    times = [NOW - (steps - 1 - i) * 120 for i in range(steps)]
    return FolderCourses(times, completed, failed or {}, [True] * steps)


def metric(name: str, processor: str = "edges", version: str = "1.0.0", mask: int = 1, at: int = END) -> MetricInfo:
    return MetricInfo(
        name, processor, version, mask, summary={"avg": 1.0}, artifact_key=f"{processor}/{version}/{name}/{at}"
    )


def window(minute: int, folders: dict[str, Any], unit: str | None = None) -> tuple[str, dict[str, Any]]:
    """Return a window with one value for each folder."""
    sums = {
        key: {"count": 1, "numeric_count": 0, "sum": 0.0, "tally": {value: 1}}
        if isinstance(value, str)
        else {"count": 1, "numeric_count": 1, "sum": float(value)}
        for key, value in folders.items()
    }
    start = minute * 60
    document = {"window_start_unix": start, "window_end_unix": start + 60, "folders": sums, "meta": {"unit": unit}}
    return str(minute), document


def steady(minute: int, level: float = 10.0) -> float:
    return level + (minute // 10 % 3 - 1) * 0.1


def measured(change: dict[str, float] | None = None, minutes: int = 600) -> list[tuple[str, dict[str, Any]]]:
    """Return ten hours in which every folder measures about 10. In the last 50 minutes some measure something else."""
    return [
        window(
            minute,
            {key: (change or {}).get(key, 10.0) if minute >= END - 50 else steady(minute) for key in "abc"},
            "mm",
        )
        for minute in range(END - minutes, END)
    ]


def service(
    found: FolderCourses | None = None,
    *,
    metrics: dict[str, list[tuple[str, dict[str, Any]]]] | None = None,
    infos: list[MetricInfo] | None = None,
    load: Load | None = None,
    clients: dict[str, bool] | None = None,
    files: tuple = (),
    newest: dict | None = None,
    folders: list[Folder] | None = None,
) -> SignalService:
    stats = MagicMock()
    stats.by_folder.return_value = found
    stats.load.return_value = load or Load(0, 1, 8)
    history = MagicMock()
    history.find.return_value = SimpleNamespace(files=list(files))
    history.newest_by_folder.return_value = newest or {}
    discovery = MagicMock()
    windows = metrics or {}
    discovery.discover_metrics_from_minio.return_value = infos or [metric(name) for name in windows]
    discovery.new_windows.side_effect = lambda one, _minutes, known, _most: (
        [(key, document) for key, document in windows[one.metric_name] if key not in known],
        True,
    )
    return SignalService(
        stats,
        lambda: folders or FOLDERS,
        lambda: clients or {},
        lambda: discovery,
        lambda: history,
        clock=lambda: NOW,
    )


WELL = courses({"a": [1] * 60, "b": [1] * 60, "c": [1] * 60})


@pytest.mark.parametrize(
    ("folder", "name", "group"),
    [
        (Folder("x", "input/x", "p"), "x", None),
        (Folder("x", "input/hall/x_1", "p"), "x_1", "hall"),
        (Folder("x", "copies/x", "p", client="press", remote_path="/data/out"), "out", "press"),
    ],
)
def test_a_folder_is_called_and_grouped_by_its_path(folder: Folder, name: str, group: str | None) -> None:
    assert (place_of(folder).name, place_of(folder).group) == (name, group)


class TestSignals:
    def test_a_signal_has_its_value_its_unit_and_what_is_usual(self) -> None:
        answer = service(WELL, metrics={"width": measured()}).describe(3600)

        (signal,) = answer["signals"]
        assert (signal["metric"], signal["processor"], signal["unit"], signal["kind"]) == (
            "width",
            "edges",
            "mm",
            "number",
        )
        assert signal["value"] == pytest.approx(10)
        low, high = signal["usual"]
        assert 9 < low < 9.9
        assert 10.1 < high < 11
        assert (signal["folders"], signal["wrong"], signal["since"]) == (3, 0, None)
        assert len(signal["values"]) == len(answer["times"]) == 60
        assert signal["values"][-1] == pytest.approx(10)
        assert answer["attention"] == []

    def test_a_value_that_left_its_usual_range_is_a_problem_from_when_it_began(self) -> None:
        answer = service(WELL, metrics={"width": measured({"b": 13.0})}).describe(3600)

        (cause,) = answer["attention"]
        assert (cause["kind"], cause["folders"], cause["metric"]) == ("drifting", ("b",), "width")
        assert cause["since"] == pytest.approx(NOW - 50 * 60, abs=600)
        assert cause["value"] == pytest.approx(13)
        assert cause["usual"][1] < 11
        assert [(one["state"], one["metric"]) for one in answer["folders"]] == [
            ("well", None),
            ("drifting", "width"),
            ("well", None),
        ]
        assert answer["signals"][0]["wrong"] == 1

    def test_a_single_odd_value_is_no_problem(self) -> None:
        windows = measured()
        windows[-3] = window(END - 3, {"b": 90.0})

        assert service(WELL, metrics={"width": windows}).describe(3600)["attention"] == []

    def test_what_is_usual_is_not_said_after_an_hour(self) -> None:
        answer = service(WELL, metrics={"width": measured({"a": 99.0}, minutes=70)}).describe(3600)

        assert answer["signals"][0]["usual"] is None
        assert answer["attention"] == []

    def test_a_folder_whose_files_fail_is_not_named_twice(self) -> None:
        failing = courses({"a": [1] * 60, "b": [1] * 60, "c": [1] * 60}, {"b": [0] * 55 + [1] * 5})

        answer = service(failing, metrics={"width": measured({"b": 13.0})}).describe(3600)

        assert [one["kind"] for one in answer["attention"]] == ["failing"]
        assert answer["attention"][0]["metric"] == "width", "what is missing while files fail"

    def test_a_share_is_never_outside_of_none_and_all(self) -> None:
        windows = [window(minute, {"a": minute % 9 > 0}) for minute in range(END - 600, END)]
        info = metric("in_focus", mask=16)

        (signal,) = service(WELL, metrics={"in_focus": windows}, infos=[info]).describe(3600)["signals"]

        assert signal["kind"] == "share"
        assert 0 <= signal["usual"][0] < signal["value"] <= signal["usual"][1] <= 1

    def test_names_are_told_by_the_share_of_the_most_frequent_one(self) -> None:
        windows = [window(minute, {"a": "round" if minute % 4 else "open"}) for minute in range(END - 600, END)]
        info = MetricInfo("shape", "edges", "1.0.0", 8, summary={"avg": None}, artifact_key="k")

        (signal,) = service(WELL, metrics={"shape": windows}, infos=[info]).describe(3600)["signals"]

        assert (signal["kind"], signal["name"]) == ("names", "round")
        assert signal["value"] == pytest.approx(0.75, abs=0.06)

    def test_places_have_no_course(self) -> None:
        info = MetricInfo("centre", "edges", "1.0.0", 32, summary={"avg": None}, artifact_key="k")

        assert service(WELL, metrics={"centre": []}, infos=[info]).describe(3600)["signals"] == []

    def test_the_version_that_measured_last_counts(self) -> None:
        old, new = metric("width", version="1.0.0", at=END - 90), metric("width", version="1.1.0", at=END)

        (signal,) = service(WELL, metrics={"width": measured()}, infos=[new, old]).describe(3600)["signals"]

        assert signal["version"] == "1.1.0"

    def test_the_metric_a_processor_names_stands_for_it(self) -> None:
        named = [Folder("a", "input/a", "edges", "1.0.0", leading="width")]

        answer = service(WELL, metrics={"area": measured(), "width": measured()}, folders=named).describe(3600)

        assert {one["metric"]: one["is_leading"] for one in answer["signals"]} == {"area": False, "width": True}

    def test_without_a_storage_the_folders_are_still_seen(self) -> None:
        asked = service(WELL)
        asked._discovery = lambda: None  # type: ignore[assignment,method-assign]

        answer = asked.describe(3600)

        assert (answer["signals"], answer["complete"]) == ([], False)
        assert [one["state"] for one in answer["folders"]] == ["well"] * 3


class TestValues:
    def test_every_folder_of_a_metric_has_a_row(self) -> None:
        answer = service(WELL, metrics={"width": measured({"c": 13.0})}).values(3600, metric="width")

        assert [row["folder"] for row in answer["rows"]] == ["a", "b", "c"]
        assert [row["since"] is not None for row in answer["rows"]] == [False, False, True]
        assert answer["rows"][2]["value"] == pytest.approx(13)
        assert len(answer["rows"][0]["values"]) == len(answer["times"])

    def test_a_group_is_shown_by_what_stands_for_each_folder(self) -> None:
        asked = service(WELL, metrics={"area": measured(), "width": measured()})

        assert [(row["folder"], row["metric"]) for row in asked.values(3600, group="weld")["rows"]] == [
            ("a", "area"),
            ("b", "area"),
        ]

    def test_a_folder_is_shown_with_everything_that_is_measured_there(self) -> None:
        asked = service(WELL, metrics={"area": measured(), "width": measured()})

        rows = asked.values(3600, folder="b")["rows"]

        assert [(row["metric"], row["is_leading"]) for row in rows] == [("area", True), ("width", False)]


def test_nothing_is_claimed_when_nobody_knows() -> None:
    answer = service(None, load=Load(None, None, None)).describe(3600)

    assert answer["available"] is False
    assert {folder["state"] for folder in answer["folders"]} == {"unknown"}
    assert answer["attention"] == []
    assert answer["load"]["per_minute"] is None


def test_failing_files_say_why_and_show_the_newest_one() -> None:
    files = (
        {"folder": "b", "error": "too dark", "name": "9.jpg"},
        {"folder": "a", "error": "too dark", "name": "8.jpg"},
        {"folder": "a", "error": "no label", "name": "7.jpg"},
        {"folder": "a", "error": "no label", "name": "6.jpg"},
    )
    answer = service(courses({"a": [1] * 60}, {"a": [0] * 55 + [1] * 5}), files=files).describe(3600)

    (cause,) = answer["attention"]
    assert (cause["folders"], cause["failed"], cause["files"]) == (("a",), 5, 10)
    assert (cause["reason"], cause["file"]["name"]) == ("no label", "8.jpg")


def test_a_silent_folder_shows_the_last_file_that_came() -> None:
    last = {"folder": "a", "name": "1.jpg", "at": "2026-01-01"}

    answer = service(courses({"a": [1] * 40 + [0] * 20}), newest={"a": last}).describe(3600)

    assert (answer["attention"][0]["kind"], answer["attention"][0]["file"]) == ("silent", last)
    assert [folder["last"] for folder in answer["folders"]] == ["2026-01-01", None, None]


def test_while_all_is_well_the_newest_files_are_shown_with_their_values() -> None:
    newest = {"a": {"folder": "a", "at": "2026-01-01"}, "b": {"folder": "b", "at": "2026-01-02"}}

    answer = service(WELL, metrics={"width": measured()}, newest=newest).describe(3600)

    (one,) = answer["newest"]  # one for each processor
    assert (one["folder"], one["metric"], one["value"]) == ("b", "width", pytest.approx(10))


def test_the_folders_are_still_seen_when_the_history_is_away() -> None:
    asked = service(courses({"a": [1] * 60}, {"a": [0] * 55 + [1] * 5}))
    history = MagicMock()
    history.newest_by_folder.side_effect = history.find.side_effect = ConnectionError
    asked._history = lambda: history  # type: ignore[method-assign]

    (cause,) = asked.describe(3600)["attention"]

    assert (cause["kind"], cause["reason"], cause["file"]) == ("failing", None, None)


def test_a_device_that_cannot_be_reached_is_said_once() -> None:
    answer = service(courses({"c": [1] * 40 + [0] * 20}), clients={"press": False}).describe(3600)

    assert [(one["kind"], one["name"], one["since"]) for one in answer["attention"]] == [("unreachable", "press", None)]


@pytest.mark.parametrize(("waiting", "minutes"), [(0, None), (8, None), (30, 15.0)])
def test_the_machine_falls_behind_when_minutes_of_work_wait(waiting: int, minutes: float | None) -> None:
    answer = service(courses({"a": [4] * 60}), load=Load(waiting, 8, 8)).describe(3600)

    assert answer["load"]["per_minute"] == 2.0
    assert answer["load"]["behind_minutes"] == minutes


def test_many_screens_ask_once() -> None:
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

    found = PipelineStats(prometheus).by_folder(180, 60, now=180)

    assert found is not None
    assert found.completed == {"a": [2, None, 0]}
    assert found.was_up == [True, False, True]


def test_the_load_is_unknown_without_an_answer() -> None:
    assert PipelineStats(FakePrometheus(reachable=False)).load() == Load(None, None, None)
