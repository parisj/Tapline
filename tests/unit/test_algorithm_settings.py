"""A processor says which settings it has, and wrong ones are named."""

from __future__ import annotations

import pytest

from src.algorithms.registry import build_default_registry
from src.algorithms.settings import Setting, find_problems, flatten, is_secret, read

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
        ({"share": 10**400}, "share is too large"),
        ({"detector": {"method": "\ud800"}}, "detector.method has characters that cannot be stored"),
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


RANGE = (
    Setting("low", 10, "Lowest", low=0, at_most="high"),
    Setting("high", 200.0, "Highest", low=0),
)


@pytest.mark.parametrize(
    ("settings", "problems"),
    [
        ({"low": 200, "high": 200}, []),
        ({"low": 201, "high": 200}, ["low must not be above high, but 201 is above 200"]),
        ({"low": 201}, ["low must not be above high, but 201 is above 200"]),  # above the default
        ({"high": 5}, ["low must not be above high, but 10 is above 5"]),
        ({"low": 201, "high": -1}, ["high must be at least 0, not -1"]),  # said once, not twice
        ({"low": "x", "high": 5}, ["low must be a whole number, not 'x'"]),
    ],
)
def test_a_lowest_value_above_the_highest_is_a_problem(settings: dict, problems: list[str]) -> None:
    assert find_problems(RANGE, settings) == problems


def test_included_processors_refuse_every_minimum_above_its_maximum() -> None:
    registry = build_default_registry()
    pairs = {
        (setting.name, setting.at_most)
        for name, version in registry.known()
        for setting in registry.create(name, version).settings
        if setting.at_most
    }

    assert pairs == {
        ("detector.min_threshold", "detector.max_threshold"),
        ("detector.min_area", "detector.max_area"),
        ("detector.min_contour_area", "detector.max_contour_area"),
        ("detector.canny_threshold1", "detector.canny_threshold2"),
        ("thresholds.min_brightness", "thresholds.max_brightness"),
    }


def test_every_included_processor_describes_itself_and_its_settings() -> None:
    registry = build_default_registry()
    for name, version in registry.known():
        processor = registry.create(name, version)
        assert (processor.name, processor.version) == (name, version)
        assert processor.description.endswith(".")
        assert all(setting.meaning for setting in processor.settings)
        assert find_problems(processor.settings, {}) == []
        assert len({setting.name for setting in processor.settings}) == len(processor.settings) > 0


@pytest.mark.parametrize(
    ("name", "value", "secret"),
    [
        ("a.password", "x", True),
        ("sasl_username", "x", True),
        ("api_token", "x", True),
        ("service.apiKey", "x", True),
        ("url", "https://user:pw@host/", True),
        ("url", "https://user:p/w@host/", True),
        ("url", "https://host/?a=1&token=x", True),
        ("url", "https://host/?a=1", False),
        ("passphrase", "x", True),
        ("db.pwd", "x", True),
        ("service.auth", "x", True),
        ("author", "x", False),
        ("password.value", "x", True),
        ("pin_password", 1234, True),
        ("use_password", True, False),
        ("targets", [{"secret": "x"}], True),
        ("max_tokens", 5, False),
        ("api_token", "", False),
        ("ssl_key_location", "/etc/key.pem", False),
        ("detector.method", "otsu", False),
    ],
)
def test_secrets_are_recognised(name: str, value: object, secret: bool) -> None:
    assert is_secret(name, value) is secret


def test_an_even_filter_size_is_refused() -> None:
    declared = build_default_registry().create("edge_detection", "2.0.0").settings

    assert find_problems(declared, {"detector": {"sobel_ksize": 4}}) == [
        "detector.sobel_ksize must be one of 1, 3, 5, 7, not 4",
    ]


@pytest.mark.parametrize("value", [["hunter2"], {"a": "hunter2"}, "hunter2", 5.5])
def test_a_problem_with_a_secret_does_not_show_it(value: object) -> None:
    for default in (5, "x", ("a",)):
        problem = Setting("api_key", default, "").problem(value) or ""
        assert "hunter2" not in problem
        assert "5.5" not in problem
