"""What is said about a cause: before, the others, how much it has cost, and never more than is known."""

from __future__ import annotations

import numpy as np
import pytest

from src.visualization.services import evidence
from src.visualization.services.pipeline_stats import FolderCourses

NAN = float("nan")
START = 1_000_000.0


def courses(completed: dict[str, list[int | None]], failed: dict[str, list[int | None]] | None = None) -> FolderCourses:
    """Return what folders finished in steps of two minutes."""
    steps = len(next(iter({**completed, **(failed or {})}.values())))
    return FolderCourses([START + i * 120 for i in range(steps)], completed, failed or {}, [True] * steps)


class TestOthers:
    def test_a_few_places_are_a_line_each(self) -> None:
        found = evidence.others(np.array([[1.0, NAN], [3.0, 4.0]]), [1.0, 4.0])

        assert (found["count"], found["now"], found["lines"]) == (2, [1.0, 4.0], [[1.0, None], [3.0, 4.0]])
        assert found["middle"] == [2.0, 4.0]
        assert (found["low"], found["high"]) == ([], [])

    def test_many_places_are_the_area_in_which_most_of_them_are(self) -> None:
        curves = np.array([[float(i), NAN] for i in range(101)])

        found = evidence.others(curves, [float(i) for i in range(101)])

        assert found["lines"] == []
        assert (found["low"], found["middle"], found["high"]) == ([10.0, None], [50.0, None], [90.0, None])
        assert found["now"] == [5.0, 95.0]  # a single odd place does not make the range

    def test_without_another_place_there_is_nothing_to_compare_with(self) -> None:
        found = evidence.others(np.zeros((0, 3)), [])

        assert (found["count"], found["now"], found["lines"], found["middle"]) == (0, None, [], [])


class TestChange:
    USUAL = (9.0, 11.0)

    def test_it_says_what_was_before_and_how_long_the_change_took(self) -> None:
        before, after = np.array([10.0, NAN, 10.2]), np.array([8.0, 6.0, 4.1, 4.0, 3.9])

        assert evidence.change(before, after, self.USUAL) == {"before": 10.1, "took": 900.0}

    def test_the_answer_is_the_same_later_although_the_value_never_stands_still(self) -> None:
        after = np.array([8.0, 6.0, *([4.4, 3.6, 4.0] * 8)])

        assert {evidence.change(np.zeros(0), after[:end], self.USUAL)["took"] for end in range(6, 26)} == {900.0}

    def test_what_was_not_measured_is_not_known(self) -> None:
        nothing = np.array([NAN, NAN])

        assert evidence.change(nothing, nothing, self.USUAL) == {"before": None, "took": None}


class TestFailures:
    def test_they_are_counted_together_in_steps_of_six_minutes(self) -> None:
        recent = courses({}, {"a": [1, 0, 0, 0, 2, 1], "b": [0, 0, 0, 1, 1, 0], "c": [9] * 6})

        found = evidence.failures(recent, ["a", "b"], since=START + 2 * 120)

        assert (found["counts"], found["failed_before"]) == ([1, 5], 1)
        assert found["times"] == [START + 2 * 120, START + 5 * 120]  # the end of each step

    def test_a_step_that_nobody_reported_on_is_not_counted_as_none(self) -> None:
        recent = courses({}, {"a": [None, None, None, 1, None, 1, 1, 0, 1]})

        found = evidence.failures(recent, ["a"], since=START + 2 * 120)

        assert (found["counts"], found["failed_before"]) == ([None, None, 2], None)

    def test_of_a_few_known_minutes_nothing_is_said_about_before(self) -> None:
        recent = courses({}, {"a": [None] * 7 + [0, 0, 5]})

        assert evidence.failures(recent, ["a"], since=START + 8 * 120)["failed_before"] is None

    def test_the_files_since_then_are_counted_place_by_place(self) -> None:
        recent = courses({"a": [3, 1, 2], "b": [5, 5, 5]}, {"a": [0, 1, 1], "b": [0, 0, 1]})

        assert evidence.worked_since(recent, ["a"], START) == {"failed": 2, "files": 5}
        assert evidence.worked_since(None, ["a"], START) == {"failed": None, "files": None}

    def test_without_prometheus_nothing_is_claimed(self) -> None:
        assert evidence.failures(None, ["a"], START) == {"times": [], "counts": [], "failed_before": None}


class TestRhythm:
    def test_it_says_how_often_files_came_and_how_many_are_missing(self) -> None:
        recent = courses({"a": [1] * 10 + [0] * 5, "b": [2] * 10 + [0] * 5})
        since = START + 9 * 120

        found = evidence.rhythm(recent, ["a", "b"], since, at=since + 600)

        assert found == {"every": 90.0, "missing": 15}  # 5 of one place and 10 of the other

    def test_the_hours_before_the_first_file_of_a_place_do_not_count(self) -> None:
        recent = courses({"a": [0] * 100 + [2] * 30 + [0] * 5})
        since = START + 129 * 120

        assert evidence.rhythm(recent, ["a"], since, at=since + 1800) == {"every": 60.0, "missing": 30}

    def test_the_missing_files_are_not_counted_when_one_place_is_not_known(self) -> None:
        recent = courses({"a": [1] * 10, "b": [0] * 9 + [1]})
        since = START + 9 * 120

        assert evidence.rhythm(recent, ["a", "b"], since, at=since + 600) == {"every": 120.0, "missing": None}

    @pytest.mark.parametrize("folders", [{"a": [1, 0, 0, 0, 0, 0]}, {"a": [None] * 6}])
    def test_with_too_few_files_no_rhythm_is_made_up(self, folders: dict[str, list[int | None]]) -> None:
        found = evidence.rhythm(courses(folders), ["a"], START + 600, START + 1200)

        assert found == {"every": None, "missing": None}

    def test_without_prometheus_nothing_is_claimed(self) -> None:
        assert evidence.rhythm(None, ["a"], START, START) == {"every": None, "missing": None}


class TestElsewhere:
    GROUPS = {"a": "bern", "b": "bern", "c": "ulm", "d": "ulm", "e": "chur", "f": None}  # noqa: RUF012

    def test_the_largest_other_group_is_named(self) -> None:
        assert evidence.elsewhere(["a"], self.GROUPS) == {"group": "ulm", "wrong": 0, "of": 2}

    def test_trouble_in_several_groups_is_compared_with_none(self) -> None:
        assert evidence.elsewhere(["a", "c"], self.GROUPS) is None
        assert evidence.elsewhere(["a"], {"a": "bern", "b": "bern"}) is None


class TestPace:
    def test_the_last_half_hour_is_held_against_the_hours_before(self) -> None:
        recent = courses({"a": [4] * 30 + [2] * 15}, {"b": [0] * 30 + [2] * 15})

        assert evidence.pace(recent) == {"now": 2.0, "before": 2.0, "failed_now": 1.0, "failed_before": 0.0}

    def test_steps_in_which_the_pipeline_was_away_do_not_count(self) -> None:
        recent = courses({"a": [None] * 10 + [4] * 20 + [2] * 15})
        recent.was_up[:10] = [False] * 10

        assert evidence.pace(recent)["before"] == 2.0

    def test_without_prometheus_nothing_is_claimed(self) -> None:
        assert set(evidence.pace(None).values()) == {None}
