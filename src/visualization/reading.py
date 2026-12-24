"""Decides whether looking at the dashboard needs a user. Changing something always does."""

from __future__ import annotations

import ipaddress
from enum import StrEnum
from typing import TYPE_CHECKING

from src.config.base import load_toml

if TYPE_CHECKING:
    from pathlib import Path

# In ``app.extensions``: True or False. While it is missing the application is closed.
SIGN_IN_KEY = "tapline.sign_in_to_look"


class Reading(StrEnum):
    """The setting ``[access] reading`` in dashboard.toml."""

    AUTO = "auto"
    OPEN = "open"
    SIGNED_IN = "signed_in"


def load_reading(path: Path) -> Reading:
    """Read the setting. A misspelled name or value raises, because it would leave the dashboard open unnoticed."""
    section = load_toml(path).get("access", {})
    if not isinstance(section, dict) or section.keys() - {"reading"}:
        msg = f"[access] in {path} has only the setting 'reading'"
        raise ValueError(msg)
    value = section.get("reading", Reading.AUTO)
    if value not in list(Reading):
        msg = f"[access] reading in {path} must be one of {', '.join(Reading)}, not {value!r}"
        raise ValueError(msg)
    return Reading(value)


def needs_sign_in(reading: Reading, host: str, *, behind_proxy: bool) -> bool:
    """Return whether looking needs a user, for a dashboard that listens on this address.

    A proxy is there to let others in, so with one the dashboard is not private, even on a local address.
    """
    if reading is Reading.AUTO:
        return behind_proxy or not _is_this_machine(host)
    return reading is Reading.SIGNED_IN


def _is_this_machine(host: str) -> bool:
    """Any name but localhost counts as another address: it can lead to one."""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host.lower() == "localhost"
