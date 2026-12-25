"""The stations of the demo: five for a first look, or a facility with six lines where something always happens."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import random

PROCESSORS = ("blob_detection", "edge_detection", "image_quality", "histogram_analysis", "contour_analysis")


@dataclass(frozen=True)
class Station:
    """A watched folder and its processor."""

    key: str
    processor: str
    group: str | None = None
    name: str = ""

    @property
    def path(self) -> str:
        """Return the folder below ``input``."""
        return f"{self.group}/{self.name}" if self.group else self.key


REMOTE_LINE = "packaging"  # its folders are on another device
FEW = tuple(Station(name, name) for name in PROCESSORS)

_LINES = {
    "incoming_goods": [("washers", "blob", 3), ("labels", "image", 3), ("seals", "contour", 2)],
    "press_shop": [("panel", "histogram", 4), ("edge", "edge", 4)],
    "welding": [("seam", "edge", 6), ("nuts", "blob", 2)],
    "paint_shop": [("film", "histogram", 6), ("gloss", "image", 2)],
    "assembly": [("screws", "blob", 4), ("gasket", "contour", 4)],
    "packaging": [("barcode", "image", 5), ("count", "blob", 3)],
}
_FAR_OFF = {"welding_seam_5": 1.6, "packaging_barcode_3": 0.62, "paint_shop_film_2": 1.18}
_KINDS = {name.split("_")[0]: name for name in PROCESSORS}


@dataclass(frozen=True)
class Facility:
    """Six lines. In every hour one station fails files, another one is silent, and in some a whole line stops."""

    stations: tuple[Station, ...]

    def files(self, station: Station, minute: int, chance: random.Random) -> tuple[int, int]:
        """Return how many files a station completed and failed in a minute."""
        hour, of_hour = divmod(minute, 60)
        place = self.stations.index(station)
        lines = list(_LINES)
        is_stopped = hour % 2 == 1 and station.group == lines[hour // 2 % len(lines)] and 2 <= of_hour < 45
        # They last beyond the hour, so that there is something to see at any time.
        is_silent = any(place == (of * 7 + 5) % len(self.stations) for of in self._running(minute, 8, 75))
        if is_stopped or is_silent:
            return 0, 0
        busy = 0.35 + 0.3 * (place * 5 % 7) / 6
        came = sum(chance.random() < busy / 2 for _ in range(2))
        is_failing = any(place == (of * 11 + 14) % len(self.stations) for of in self._running(minute, 20, 70))
        if is_failing:
            came += 1
        failed = sum(chance.random() < 0.4 for _ in range(came)) if is_failing else 0
        return came - failed, failed

    def measured_at(self, station: Station, report: dict[str, Any]) -> dict[str, Any]:
        """Shift the numbers of a station: no two cameras see the same, and a few see something else entirely."""
        place = self.stations.index(station)
        factor = 1 + 0.05 * ((place * 7 % 11) / 5 - 1)
        factor *= _FAR_OFF.get(station.key, 1)
        found = {
            name: round(value * factor, 3) if isinstance(value, float) else value for name, value in report.items()
        }
        if "in_focus" in found:
            found["in_focus"] = found["sharpness"] > 120
        return found

    @staticmethod
    def _running(minute: int, begin: int, length: int) -> list[int]:
        """Return the hours whose incident is going on."""
        return [hour for hour in (minute // 60 - 1, minute // 60) if 0 <= minute - hour * 60 - begin < length]


FACILITY = Facility(
    tuple(
        Station(f"{line}_{name}_{i}", _KINDS[kind], line, f"{name}_{i}")
        for line, parts in _LINES.items()
        for name, kind, count in parts
        for i in range(1, count + 1)
    )
)
