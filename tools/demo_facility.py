"""The folders of the demo: five for a first look, six places with 48 folders, or 24 places with more than a thousand.

Something always happens in the last two.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from itertools import chain
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import random

PROCESSORS = ("blob_detection", "edge_detection", "image_quality", "histogram_analysis", "contour_analysis")
DATA_PROCESSORS = ("vibration", "table_check", "log_scan", "sound_level")


@dataclass(frozen=True)
class Watched:
    """A folder of the demo and its processor."""

    key: str
    processor: str
    group: str | None = None
    name: str = ""

    @property
    def path(self) -> str:
        """Return the folder below ``input``."""
        return f"{self.group}/{self.name}" if self.group else self.key


REMOTE_GROUP = "packaging"  # its folders are on another device
FEW = tuple(Watched(name, name) for name in PROCESSORS)

_PLACES = {
    "basel": [("camera", "edge_detection", 4), ("export", "table_check", 3), ("film", "histogram_analysis", 3)],
    "bern": [("machine", "vibration", 5), ("host", "log_scan", 2)],
    "geneva": [("line", "sound_level", 4), ("export", "table_check", 3)],
    "lugano": [("machine", "vibration", 5), ("line", "sound_level", 2)],
    "packaging": [("label", "image_quality", 4)],
    "zurich": [("camera", "edge_detection", 4), ("host", "log_scan", 6), ("tray", "blob_detection", 3)],
}

# What there is at a place of the large one, with its processor.
_KINDS = (
    ("line", "sound_level"),
    ("machine", "vibration"),
    ("host", "log_scan"),
    ("camera", "edge_detection"),
    ("export", "table_check"),
    ("label", "image_quality"),
    ("tray", "blob_detection"),
    ("film", "histogram_analysis"),
)
_MORE_PLACES = (
    *("aarau", "baden", "biel", "chur", "davos", "fribourg", "glarus", "lausanne", "locarno", "luzern"),
    *("montreux", "neuchatel", "olten", "sion", "solothurn", "thun", "winterthur", "zug"),
)

# Counted from the start of the demo, so that whoever opens it finds the same: something fails, something does not
# come, and a value has left its usual range.
_START = int(time.time()) // 60


@dataclass(frozen=True)
class _Trouble:
    """What goes wrong again and again, each time in the next of a few places."""

    where: tuple[tuple[str, ...], ...]
    began: int  # minutes before the demo started
    lasts: int
    every: int

    def at(self, minute: int) -> tuple[str, ...]:
        """Return the folders it is about in a minute."""
        turn, phase = divmod(minute - (_START - self.began), self.every)
        return self.where[turn % len(self.where)] if phase < self.lasts else ()

    def since(self, minute: int) -> int:
        """Return for how many minutes it has lasted."""
        return (minute - (_START - self.began)) % self.every


def _several(group: str, name: str, *numbers: int) -> tuple[str, ...]:
    return tuple(f"{group}_{name}_{i}" for i in numbers)


# The last numbers of a kind only exist at the large one.
FAILING = _Trouble(
    (
        _several("zurich", "host", 1, 2, 3, 5, *range(7, 17)),
        _several("geneva", "export", 2),
        _several("basel", "camera", 3),
    ),
    52,
    130,
    170,
)
SILENT = _Trouble(
    (
        _several("lugano", "machine", 1, 2, 4, *range(6, 15)),
        _several("zurich", "tray", 2),
        _several("bern", "host", 1),
    ),
    28,
    95,
    150,
)
DRIFTING = _Trouble(
    (_several("geneva", "line", 3), _several("bern", "machine", 2), _several("packaging", "label", 3)), 84, 170, 230
)


@dataclass(frozen=True)
class Facility:
    """Folders in several places, and what happens in them."""

    folders: tuple[Watched, ...]

    def files(self, folder: Watched, minute: int, chance: random.Random) -> tuple[int, int]:
        """Return how many files a folder completed and failed in a minute."""
        place = _ORDER[folder]
        if folder.key in SILENT.at(minute) or (minute + place) % (1 + place % 3) or chance.random() < 0.06:
            return 0, 0
        turn = minute // (1 + place % 3)
        failed = folder.key in FAILING.at(minute) and (FAILING.since(minute) < 3 or (turn * 3 + place) % 5 < 2)
        return int(not failed), int(failed)

    def shift(self, folder: Watched, minute: int) -> float:
        """Return how far a value is from that of the others. No two folders measure exactly the same."""
        place = _ORDER[folder]
        away = 0.05 * ((place * 7 % 11) / 5 - 1)
        if folder.key in DRIFTING.at(minute):
            away += 0.45 * min(1.0, DRIFTING.since(minute) / 15)
        return 1 + away

    def measured_at(self, folder: Watched, minute: int, report: dict[str, Any]) -> dict[str, Any]:
        """Shift the numbers of a report by what is special about its folder."""
        factor = self.shift(folder, minute)
        found = {
            name: round(value * factor, 3) if isinstance(value, float) else value for name, value in report.items()
        }
        if "in_focus" in found:
            found["in_focus"] = found["sharpness"] > 120
        return found


def _folders(places: dict[str, list[tuple[str, str, int]]]) -> tuple[Watched, ...]:
    return tuple(
        Watched(f"{group}_{name}_{i}", processor, group, f"{name}_{i}")
        for group, parts in places.items()
        for name, processor, count in parts
        for i in range(1, count + 1)
    )


def _large() -> tuple[Watched, ...]:
    """Return the folders of the others and many more: up to 24 of a kind at a place, and more places."""
    grown = {
        group: [(name, processor, 4 * count) for name, processor, count in parts] for group, parts in _PLACES.items()
    }
    more = {
        group: [(*_KINDS[(at + 3 * turn) % len(_KINDS)], 7 + (5 * at + 7 * turn) % 11) for turn in range(4)]
        for at, group in enumerate(_MORE_PLACES)
    }
    return _folders(grown | more)


FACILITY = Facility(_folders(_PLACES))
LARGE = Facility(_large())
_ORDER = {folder: place for place, folder in enumerate(dict.fromkeys(chain(FACILITY.folders, LARGE.folders)))}
