"""The settings a processor has: their names, defaults, meanings and limits.

A processor declares them once. Reading a value, checking a file, showing it in the dashboard and writing a new file
all use this declaration. A dot in a name stands for a section of the TOML file: ``detector.min_area`` is ``min_area``
under ``[detector]``.
"""

from __future__ import annotations

import difflib
import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

Value = bool | int | float | str | tuple[str, ...]
_LONGEST = 500
_SHOWN = 60
_NAMES_OF_SECRETS = (
    r"passw|passphrase|pwd|secret|token(?!s)|credential|api_?key|access_?key|private_?key|sasl_username"
    r"|(?:^|[_.-])auth(?:$|[_.-])"
)
_SPEAKS_OF_ONE = re.compile(_NAMES_OF_SECRETS, re.IGNORECASE)
_ADDRESS_WITH_ONE = re.compile(rf"://\S*@|[?&][^=&]*(?:{_NAMES_OF_SECRETS})[^=&]*=", re.IGNORECASE)
HIDDEN = "hidden"
_MOST = 2**53  # beyond it a browser cannot tell whole numbers apart


@dataclass(frozen=True)
class Setting:
    """One setting. The type of the default is the type of the setting. ``words`` are allowed in place of a number.

    ``only_in_file`` keeps it out of the dashboard. Use it for files and addresses a processor opens: whoever can choose
    a model file can run code in the worker. ``at_most`` names another setting this one must not be above, for a lowest
    and a highest value that belong together.
    """

    name: str
    default: Value
    meaning: str
    low: float | None = None
    high: float | None = None
    choices: tuple[str, ...] = ()
    words: tuple[str, ...] = ()
    only_in_file: bool = False
    at_most: str = ""

    @property
    def kind(self) -> str:
        """Name the type, for a form."""
        if isinstance(self.default, bool):
            return "boolean"
        kinds = {int: "whole", float: "number", str: "text", tuple: "list"}
        return kinds[type(self.default)]

    def limits(self) -> dict[str, Any]:
        """Return what a form has to know."""
        return {"kind": self.kind, "low": self.low, "high": self.high, "choices": self.choices, "words": self.words}

    def convert(self, value: Any) -> Any:  # noqa: ANN401  the type is the one of the setting
        """Turn a value without problems into the type of the setting, for example 5 into 5.0."""
        if value in self.words:
            return value
        return list(value) if self.kind == "list" else type(self.default)(value)

    def problem(self, value: object) -> str | None:
        """Say what is wrong with a value, or return None."""
        if isinstance(value, str) and value in self.words:
            return None
        is_hidden = has_secret_name(self.name) or (isinstance(value, str) and is_secret(self.name, value))
        wrong = "not this" if is_hidden else f"not {_shown(value)}"
        if self.kind == "list":
            return self._problem_of_list(value, wrong)
        if isinstance(value, int) and not isinstance(value, bool) and abs(value) > _MOST:
            return f"{self.name} is too large"
        if isinstance(value, str) and not _can_be_stored(value):
            return f"{self.name} has characters that cannot be stored"
        expected = self._expected_type(value)
        if expected:
            return f"{' or '.join((f'{self.name} must be {expected}', *self.words))}, {wrong}"
        if isinstance(value, str) and len(value) > _LONGEST:
            return f"{self.name} is too long"
        if self.choices and str(value).lower() not in self.choices:
            return f"{self.name} must be one of {', '.join(self.choices)}, {wrong}"
        if self.low is not None and float(str(value)) < self.low:
            return f"{self.name} must be at least {self.low:g}, {wrong}"
        if self.high is not None and float(str(value)) > self.high:
            return f"{self.name} must be at most {self.high:g}, {wrong}"
        return None

    def _problem_of_list(self, value: object, wrong: str) -> str | None:
        if not isinstance(value, list | tuple) or not all(isinstance(i, str) and _can_be_stored(i) for i in value):
            return f"{self.name} must be a list of texts, {wrong}"
        if not value:
            return f"{self.name} needs at least one entry"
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


def is_secret(name: str, value: object) -> bool:
    """Say whether a value must not be shown: a password by its name, inside of an address, or in a list of tables."""
    if isinstance(value, dict):
        return any(is_secret(f"{name}.{key}", item) for key, item in value.items())
    if isinstance(value, list | tuple):
        return any(is_secret(name, item) for item in value)
    if isinstance(value, bool) or value is None or value == "":
        return False
    return has_secret_name(name) or (isinstance(value, str) and bool(_ADDRESS_WITH_ONE.search(value)))


def has_secret_name(name: str) -> bool:
    """Say whether a name, or the section it is in, speaks of a password or a key."""
    return bool(_SPEAKS_OF_ONE.search(name))


def _can_be_stored(text: str) -> bool:
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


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
        setting.name: setting.convert(given[setting.name]) if setting.name in given else setting.default
        for setting in declared
    }


def find_problems(declared: Iterable[Setting], settings: Mapping[str, Any]) -> list[str]:
    """Say what is wrong with the settings of a file: names, values, and values that contradict each other.

    A misspelled name would otherwise have no effect.
    """
    declared = tuple(declared)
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
    return problems + list(find_contradictions(declared, settings).values())


def find_contradictions(declared: tuple[Setting, ...], settings: Mapping[str, Any]) -> dict[str, str]:
    """Say which settings are above another one they belong to, by their name.

    Defaults count too: a file can contradict them with a single value. A value that is wrong by itself is left out,
    because it has a problem already.
    """
    given = flatten(settings)
    right = {}
    for setting in declared:
        value = given.get(setting.name, setting.default)
        if isinstance(value, int | float) and not setting.problem(value):
            right[setting.name] = value
    return {
        s.name: f"{s.name} must not be above {s.at_most}, but {right[s.name]:g} is above {right[s.at_most]:g}"
        for s in declared
        if s.at_most and s.name in right and s.at_most in right and right[s.name] > right[s.at_most]
    }


def _shown(value: object) -> str:
    text = str(value).lower() if isinstance(value, bool) else repr(value)
    return text if len(text) <= _SHOWN else f"{text[:_SHOWN]}…"
