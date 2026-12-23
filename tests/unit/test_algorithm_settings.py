"""A processor says which settings it has, and wrong ones are named."""

from __future__ import annotations

import pytest

from src.algorithms.registry import build_default_registry
from src.algorithms.settings import Setting, find_problems, flatten, read

DECLARED = (
    Setting("detector.min_area", 100, "Smallest area", low=0),
    Setting("detector.method", "otsu", "How to divide", choices=("otsu", "simple")),
    Setting("share", 0.5, "A share", low=0, high=1),
    Setting("by_color", True, "Whether"),  # noqa: FBT003
)


def test_values_come_from_the_file_and_otherwise_from_the_default() -> None:
    assert read(DECLARED, {"detector": {"min_area": 7}, "share": 1}) == {
        "detector.min_area": 7,
        "detector.method": "otsu",
        "share": 1.0,
        "by_color": True,
    }


def test_sections_become_part_of_the_name() -> None:
    assert flatten({"a": {"b": {"c": 1}}, "d": [2]}) == {"a.b.c": 1, "d": [2]}


@pytest.mark.parametrize(
    ("settings", "problem"),
    [
        ({"detector": {"min_aera": 5}}, "detector.min_aera is not a setting. Did you mean detector.min_area?"),
        ({"zzz": 5}, "zzz is not a setting"),
        ({"detector": {"min_area": "big"}}, "detector.min_area must be a whole number, not 'big'"),
        ({"detector": {"min_area": 1.5}}, "detector.min_area must be a whole number, not 1.5"),
        ({"detector": {"min_area": True}}, "detector.min_area must be a whole number, not true"),
        ({"detector": {"min_area": -1}}, "detector.min_area must be at least 0, not -1"),
        ({"share": 1.5}, "share must be at most 1, not 1.5"),
        ({"share": float("nan")}, "share must be a number, not nan"),
        ({"detector": {"method": "other"}}, "detector.method must be one of otsu, simple, not 'other'"),
        ({"by_color": 1}, "by_color must be true or false, not 1"),
        ({"detector": 3}, "detector is a section: write [detector], and its settings below"),
    ],
)
def test_a_wrong_setting_is_named(settings: dict, problem: str) -> None:
    assert find_problems(DECLARED, settings) == [problem]


def test_right_settings_have_no_problem() -> None:
    assert find_problems(DECLARED, {"detector": {"min_area": 0, "method": "Simple"}, "share": 1}) == []


def test_every_included_processor_describes_itself_and_its_settings() -> None:
    registry = build_default_registry()
    for name, version in registry.known():
        processor = registry.create(name, version)
        assert (processor.name, processor.version) == (name, version)
        assert processor.description.endswith(".")
        assert all(setting.meaning for setting in processor.settings)
        assert find_problems(processor.settings, {}) == []
        assert len({setting.name for setting in processor.settings}) == len(processor.settings) > 0
