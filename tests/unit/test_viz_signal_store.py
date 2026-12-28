"""What was measured in a day, small enough to stay in memory."""

from __future__ import annotations

import numpy as np
import pytest

from src.visualization.services.signal_store import SignalCourse, means, outside_since, usual, usual_share


def window(minute: int, folder: str, total: float, count: int) -> dict:
    sums = {folder: {"count": count, "numeric_count": count, "sum": total}}
    return {"window_start_unix": minute * 60, "window_end_unix": minute * 60 + 60, "folders": sums}


def test_windows_become_steps_and_a_step_without_values_is_unknown() -> None:
    course = SignalCourse()
    course.add([("1", window(100, "a", 6, 2)), ("2", window(101, "a", 3, 1)), ("3", window(108, "a", 5, 1))])

    found = means(*course.steps(["a", "unknown"], end=110, step=2, count=5))

    np.testing.assert_array_equal(found[0], [3, np.nan, np.nan, np.nan, 5])
    assert np.isnan(found[1]).all()


def test_two_windows_of_a_minute_are_added_up() -> None:
    """After a restart the aggregation writes a second document for the same minute."""
    course = SignalCourse()
    course.add([("1", window(100, "a", 6, 2)), ("2", window(100, "a", 1, 1))])

    totals, counts = course.steps(["a"], end=101, step=1, count=1)

    assert (totals[0, 0], counts[0, 0]) == (7, 3)


def test_a_day_later_the_same_minute_is_a_new_one() -> None:
    course = SignalCourse()
    course.add([("2", window(1540, "a", 9, 1)), ("1", window(100, "a", 1, 1))])  # the older one comes late

    totals, _ = course.steps(["a"], end=1541, step=1, count=1)

    assert totals[0, 0] == 9


def test_windows_nobody_asks_for_are_forgotten() -> None:
    course = SignalCourse()
    course.add([("1", window(100, "a", 1, 1)), ("2", window(200, "a", 1, 1)), ("3", {})])

    course.forget(150 * 60)

    assert set(course.known) == {"2"}


def test_a_new_name_takes_the_place_of_a_rare_one() -> None:
    def named(minute: int, **tally: int) -> dict:
        sums = {"a": {"count": sum(tally.values()), "numeric_count": 0, "sum": 0.0, "tally": tally}}
        return {"window_start_unix": minute * 60, "window_end_unix": minute * 60 + 60, "folders": sums}

    course = SignalCourse()
    course.add([(f"old{i}", named(i, **{f"old{i}": 1})) for i in range(12)])
    course.add([(f"new{i}", named(100 + i, new=3)) for i in range(20)])

    assert course.leading == "new"
    totals, counts = course.steps(["a"], end=120, step=20, count=1)
    assert (totals[0, 0], counts[0, 0]) == (60, 60)


def test_half_a_day_of_odd_values_does_not_make_them_usual() -> None:
    values = np.array([[10.0, 10.2, 9.8] * 28 + [30.0] * 60])

    ((low, high),) = usual(values)

    assert 8 < low < 9.8
    assert 10.2 < high < 13


def test_what_is_never_negative_has_no_negative_range() -> None:
    ((low, _),) = usual(np.array([[0.0, 1.0, 5.0] * 8]))

    assert low == 0


def test_a_share_that_moves_with_what_is_measured_stays_usual() -> None:
    """Of many files hardly anything is chance, but the share itself goes up and down all day."""
    shares = np.array([[0.7, 0.8, 0.9, 1.0, 0.9, 0.8] * 4])

    ((low, high),) = usual_share(shares * 1000, np.full((1, 24), 1000.0))

    assert low < 0.7
    assert high == 1.0


def test_a_share_of_few_files_may_jump() -> None:
    few = usual_share(np.full((1, 20), 1.8), np.full((1, 20), 2.0))
    many = usual_share(np.full((1, 20), 180.0), np.full((1, 20), 200.0))

    assert few[0, 1] - few[0, 0] > 4 * (many[0, 1] - many[0, 0])


@pytest.mark.parametrize(
    ("values", "since"),
    [
        ([5, 5, 9, 9, 9], 2),
        ([5, 5, 5, 9, 9], None),
        ([5, 9, 9, 9, 5], None),
        ([9, np.nan, 9, np.nan, 9], 0),
        ([np.nan] * 5, None),
    ],
)
def test_only_what_stays_outside_is_a_problem(values: list[float], since: int | None) -> None:
    assert outside_since(np.array(values, float), 4, 6) == since
