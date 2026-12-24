"""What needs somebody is found, and what has one cause is said once."""

from __future__ import annotations

import pytest

from src.visualization.services.attention import Course, Kind, Station, Trouble, joined, trouble_of

STEP = 120
STEPS = 60
TIMES = [1000.0 + STEP * (i + 1) for i in range(STEPS)]
STEADY = [1, 0, 2, 1, 0, 1] * 10  # never more than one step without a file


def course(completed: list[int | None], failed: dict[int, int] | None = None) -> Course:
    return Course(completed, [None if done is None else (failed or {}).get(i, 0) for i, done in enumerate(completed)])


def look(completed: list[int | None], failed: dict[int, int] | None = None) -> Trouble | None:
    return trouble_of("a", course(completed, failed), TIMES, STEP)


def test_a_station_that_works_as_usual_is_not_mentioned() -> None:
    assert look(STEADY) is None


def test_failures_are_counted_from_the_first_of_the_series() -> None:
    found = look(STEADY, {2: 3, 50: 1, 54: 2, 59: 1})

    assert found is not None
    assert (found.kind, found.since) == (Kind.FAILING, TIMES[50] - STEP)
    assert found.failed == 4  # not the three long before
    assert found.files == 4 + sum(STEADY[50:])


def test_failures_that_are_over_are_not_mentioned() -> None:
    assert look(STEADY, {2: 3, 30: 9}) is None


def test_a_station_is_silent_when_its_pause_is_longer_than_usual() -> None:
    found = look([*STEADY[:40], *[0] * 20])

    assert found is not None
    assert (found.kind, found.since) == (Kind.SILENT, TIMES[39])


def test_a_station_that_works_in_batches_may_pause() -> None:
    batches = ([3, 3] + [0] * 13) * 4
    assert look(batches) is None
    assert look(([1] * 9 + [0] * 11) * 2 + [1] * 9 + [0] * 11) is None


def test_an_earlier_outage_does_not_make_the_next_one_usual() -> None:
    found = look([*[1] * 10, *[0] * 20, *[1] * 10, *[0] * 20])

    assert found is not None
    assert (found.kind, found.since) == (Kind.SILENT, TIMES[39])


@pytest.mark.parametrize("completed", [[0] * STEPS, [None] * STEPS, [0] * 50 + [1, 0, 0, 0, 0, 0, 0, 0, 0, 0]])
def test_nothing_is_said_about_a_station_nobody_knows_yet(completed: list[int | None]) -> None:
    assert look(completed) is None


def test_a_station_is_not_silent_when_nobody_reported() -> None:
    assert look([*STEADY[:40], *[None] * 20]) is None


STATIONS = [Station(f"{group}{i}", f"processor{i % 4}", group) for group in ("weld", "paint") for i in range(8)]


def silent(key: str, since: float = 0) -> Trouble:
    return Trouble(Kind.SILENT, (key,), since)


def failing(key: str, failed: int = 1, since: float = 0) -> Trouble:
    return Trouble(Kind.FAILING, (key,), since, failed=failed, files=failed)


def test_a_line_that_stops_is_one_entry() -> None:
    found = joined([silent(f"weld{i}", since=i * 30) for i in range(8)], STATIONS)

    assert [(one.scope, one.name, len(one.stations), one.since) for one in found] == [("group", "weld", 8, 0)]


def test_a_facility_that_stops_is_one_entry() -> None:
    found = joined([silent(station.key) for station in STATIONS], STATIONS)

    assert [(one.scope, len(one.stations)) for one in found] == [("all", 16)]


def test_a_processor_that_fails_everywhere_is_one_entry() -> None:
    of_one = [station.key for station in STATIONS if station.processor == "processor1"]

    (found,) = joined([failing(key, failed=2) for key in of_one], STATIONS)

    assert (found.scope, found.name, found.failed) == ("processor", "processor1", 8)


def test_what_began_at_different_times_stays_apart() -> None:
    assert (
        len(joined([silent("weld0"), silent("weld1", 5000), silent("weld2", 9000), silent("weld3", 20000)], STATIONS))
        == 4
    )


def test_two_stations_are_no_line() -> None:
    assert len(joined([silent("weld0"), silent("weld1")], STATIONS)) == 2


def test_the_order_is_that_in_which_somebody_should_look() -> None:
    line = [silent(f"paint{i}", since=500) for i in range(5)]

    found = joined([silent("weld0", since=10), failing("weld1", 2), failing("weld2", 9, since=9000), *line], STATIONS)

    assert [one.stations[0] for one in found] == ["paint0", "weld2", "weld1", "weld0"]
