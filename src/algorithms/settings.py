"""The settings a processor has: their names, defaults, meanings and limits.

A processor declares them once. Reading a value, checking a file, showing it in the dashboard and writing a new file
all use this declaration. A dot in a name stands for a section of the TOML file: ``detector.min_area`` is ``min_area``
under ``[detector]``.
"""

from __future__ import annotations

import difflib
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

Value = bool | int | float | str


@dataclass(frozen=True)
class Setting:
    """One setting. The type of the default is the type of the setting."""

    name: str
    default: Value
    meaning: str
    low: float | None = None
    high: float | None = None
    choices: tuple[str, ...] = ()

    def problem(self, value: object) -> str | None:
        """Say what is wrong with a value, or return None."""
        wrong = f"not {_shown(value)}"
        expected = self._expected_type(value)
        if expected:
            return f"{self.name} must be {expected}, {wrong}"
        if self.choices and str(value).lower() not in self.choices:
            return f"{self.name} must be one of {', '.join(self.choices)}, {wrong}"
        if self.low is not None and float(str(value)) < self.low:
            return f"{self.name} must be at least {self.low:g}, {wrong}"
        if self.high is not None and float(str(value)) > self.high:
            return f"{self.name} must be at most {self.high:g}, {wrong}"
        return None

    def _expected_type(self, value: object) -> str | None:
        """Name the type the value should have, if it has another one. In Python a bool is an int too."""
        if isinstance(self.default, bool):
            return None if isinstance(value, bool) else "true or false"
        if isinstance(self.default, str):
            return None if isinstance(value, str) else "a text"
        if isinstance(self.default, int):
            return None if isinstance(value, int) and not isinstance(value, bool) else "a whole number"
        is_number = isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
        return None if is_number else "a number"


def flatten(settings: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    """Turn sections into names with dots."""
    flat: dict[str, Any] = {}
    for key, value in settings.items():
        if isinstance(value, dict):
            flat |= flatten(value, f"{prefix}{key}.")
        else:
            flat[f"{prefix}{key}"] = value
    return flat


def read(declared: Iterable[Setting], settings: Mapping[str, Any]) -> dict[str, Any]:
    """Return the value of every declared setting: from the file, otherwise the default."""
    given = flatten(settings)
    return {
        setting.name: type(setting.default)(given[setting.name]) if setting.name in given else setting.default
        for setting in declared
    }


def find_problems(declared: Iterable[Setting], settings: Mapping[str, Any]) -> list[str]:
    """Say what is wrong with the settings of a file. A misspelled name would otherwise have no effect."""
    known = {setting.name: setting for setting in declared}
    problems = []
    for name, value in flatten(settings).items():
        if name in known:
            problem = known[name].problem(value)
            if problem:
                problems.append(problem)
            continue
        if any(other.startswith(f"{name}.") for other in known):
            problems.append(f"{name} is a section: write [{name}], and its settings below")
            continue
        similar = difflib.get_close_matches(name, known, n=1)
        problems.append(f"{name} is not a setting" + (f". Did you mean {similar[0]}?" if similar else ""))
    return problems


def _shown(value: object) -> str:
    return str(value).lower() if isinstance(value, bool) else repr(value)
