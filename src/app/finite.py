"""Keeping NaN and infinity out of stored documents.

Python's JSON encoder writes them as `NaN` and `Infinity`, which is not JSON: browsers and most other readers reject
the whole document.
"""

from __future__ import annotations

import math
from typing import Any


def is_finite(value: object) -> bool:
    """Tell whether a JSON value holds only numbers a float can represent."""
    if isinstance(value, (int, float)):
        try:
            return math.isfinite(value)
        except OverflowError:  # an integer beyond the float range
            return False
    if isinstance(value, dict):
        return all(is_finite(item) for item in value.values())
    if isinstance(value, list):
        return all(is_finite(item) for item in value)
    return True


def non_finite_to_none(document: dict[str, Any]) -> dict[str, Any]:
    """Copy a JSON object with None in place of every number that is not finite."""
    return {key: _clean(value) for key, value in document.items()}


def _clean(value: object) -> object:
    if isinstance(value, dict):
        return non_finite_to_none(value)
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return value if is_finite(value) else None
