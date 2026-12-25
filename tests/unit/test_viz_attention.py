"""What needs somebody is found, and what has one cause is said once."""

from __future__ import annotations

import pytest

from src.visualization.services.attention import (
    Course,
    Episode,
    Kind,
    Source,
    Trouble,
    episodes,
    joined,
    trouble_of,
)

STEP = 120
STEPS = 60
TIMES = [1000.0 + STEP * (i + 1) for i in range(STEPS)]
STEADY = [1, 0, 2, 1, 0, 1] * 10  # never more than one step without a file


def course(completed: list[int | None], failed: dict[int, int] | None = None) -> Course:
    return Course(completed, [None if done is None else (failed or {}).get(i, 0) for i, done in enumerate(completed)])


def look(completed: list[int | None], failed: dict[int, int] | None = None) -> Trouble | None:
    return trouble_of("a", course(completed, failed), TIMES, STEP)


def test_a_folder_that_works_as_usual_is_not_mentioned() -> None:
    assert look(STEADY) is None


def test_failures_are_counted_from_the_first_of_the_series() -> None:
    found = look(STEADY, {2: 3, 50: 1, 54: 2, 59: 1})

    assert found is not None
    assert (found.kind, found.since) == (Kind.FAILING, TIMES[50] - STEP)
    assert found.failed == 4  # not the three long before
    assert found.files == 4 + sum(STEADY[50:])


def test_failures_that_are_over_are_not_mentioned() -> None:
    assert look(STEADY, {2: 3, 30: 9}) is None


def test_a_folder_is_silent_when_its_pause_is_longer_than_usual() -> None:
    found = look([*STEADY[:40], *[0] * 20])

    assert found is not None
    assert (found.kind, found.since) == (Kind.SILENT, TIMES[39])


def test_a_folder_that_works_in_batches_may_pause() -> None:
    batches = ([3, 3] + [0] * 13) * 4
    assert look(batches) is None
    assert look(([1] * 9 + [0] * 11) * 2 + [1] * 9 + [0] * 11) is None


def test_an_earlier_outage_does_not_make_the_next_one_usual() -> None:
    found = look([*[1] * 10, *[0] * 20, *[1] * 10, *[0] * 20])

    assert found is not None
    assert (found.kind, found.since) == (Kind.SILENT, TIMES[39])


@pytest.mark.parametrize("completed", [[0] * STEPS, [None] * STEPS, [0] * 50 + [1, 0, 0, 0, 0, 0, 0, 0, 0, 0]])
def test_nothing_is_said_about_a_folder_nobody_knows_yet(completed: list[int | None]) -> None:
    assert look(completed) is None


def test_a_folder_is_not_silent_when_nobody_reported() -> None:
    assert look([*STEADY[:40], *[None] * 20]) is None


def test_a_restart_during_an_outage_does_not_hide_it() -> None:
    found = look([*STEADY[:40], *[0] * 6, None, *[0] * 13])

    assert found is not None
    assert (found.kind, found.since) == (Kind.SILENT, TIMES[39])


SOURCES = [Source(f"{group}{i}", f"processor{i % 4}", group) for group in ("weld", "paint") for i in range(8)]


def silent(key: str, since: float = 0) -> Trouble:
    return Trouble(Kind.SILENT, (key,), since)


def failing(key: str, failed: int = 1, since: float = 0) -> Trouble:
    return Trouble(Kind.FAILING, (key,), since, failed=failed, files=failed)


def test_a_group_that_stops_is_one_entry() -> None:
    found = joined([silent(f"weld{i}", since=i * 30) for i in range(8)], SOURCES)

    assert [(one.scope, one.name, len(one.folders), one.since) for one in found] == [("group", "weld", 8, 0)]


def test_a_facility_that_stops_is_one_entry() -> None:
    found = joined([silent(folder.key) for folder in SOURCES], SOURCES)

    assert [(one.scope, len(one.folders)) for one in found] == [("all", 16)]


def test_a_processor_that_fails_everywhere_is_one_entry() -> None:
    of_one = [folder.key for folder in SOURCES if folder.processor == "processor1"]

    (found,) = joined([failing(key, failed=2) for key in of_one], SOURCES)

    assert (found.scope, found.name, found.failed) == ("processor", "processor1", 8)


def test_what_began_at_different_times_stays_apart() -> None:
    assert (
        len(joined([silent("weld0"), silent("weld1", 5000), silent("weld2", 9000), silent("weld3", 20000)], SOURCES))
        == 4
    )


def test_two_folders_are_no_group() -> None:
    assert len(joined([silent("weld0"), silent("weld1")], SOURCES)) == 2


def test_two_folders_of_a_group_with_the_same_processor_have_one_cause() -> None:
    (found,) = joined([failing("weld0", 2), failing("weld4", 3)], SOURCES)

    assert (found.scope, found.folders, found.failed) == ("kin", ("weld0", "weld4"), 5)


def drifting(key: str, metric: str) -> Trouble:
    return Trouble(Kind.DRIFTING, (key,), 0, metric=metric)


def test_only_what_leaves_its_range_in_the_same_metric_belongs_together() -> None:
    found = joined([drifting("weld0", "speed"), drifting("weld4", "speed"), drifting("weld4", "heat")], SOURCES)

    assert [(one.metric, len(one.folders)) for one in found] == [("speed", 2), ("heat", 1)]


def test_the_order_is_that_in_which_somebody_should_look() -> None:
    group = [silent(f"paint{i}", since=500) for i in range(5)]

    found = joined([silent("weld0", since=10), failing("weld1", 2), failing("weld2", 9, since=9000), *group], SOURCES)

    assert [one.folders[0] for one in found] == ["paint0", "weld2", "weld1", "weld0"]


def test_what_is_over_is_remembered_with_its_beginning_and_end() -> None:
    completed: list[int | None] = [*STEADY[:20], *[0] * 15, *STEADY[35:]]

    found = episodes(course(completed, {3: 1, 6: 2}), TIMES, STEP)

    assert [(one.kind, one.since, one.until) for one in found] == [
        (Kind.FAILING, TIMES[3] - STEP, TIMES[6]),
        (Kind.SILENT, TIMES[18], TIMES[35] - STEP),
    ]
    assert found[0].failed == 3


def test_failures_end_when_the_folder_falls_silent() -> None:
    found = episodes(course([*STEADY[:40], *[0] * 20], {39: 1}), TIMES, STEP)

    assert [(one.kind, one.until) for one in found] == [(Kind.FAILING, TIMES[39]), (Kind.SILENT, None)]
