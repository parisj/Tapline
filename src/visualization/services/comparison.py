"""The same metric at every station, on one scale, and the stations that differ from the others."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from statistics import median
from typing import TYPE_CHECKING, Any

from src.visualization.course import course

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from src.visualization.discovery import MetricInfo

PEERS = 4  # fewer do not say what is usual
FAR = 3.5  # times the usual distance from the middle, a common limit for the modified z-score
_NORMAL = 1.4826  # makes the median distance comparable with a standard deviation
_LEAST_SHARE = 0.02  # of the middle: when all stations agree to the last digit, a tiny difference is none


@dataclass
class StationValues:
    """What one station measured in a period."""

    station: str
    count: int = 0
    mean: float | None = None
    min: float | None = None
    max: float | None = None
    trend: list[dict[str, Any]] = field(default_factory=list)
    tally: dict[str, int] = field(default_factory=dict)
    differs: bool = False  # from the stations with the same processor


def values_by_station(windows: Iterable[Mapping[str, Any]]) -> list[StationValues]:
    """Join the windows of a metric for each station, the stations in the order of their names."""
    parts: dict[str, list[dict[str, Any]]] = {}
    for window in windows:
        for station, sums in (window.get("stations") or {}).items():
            time = {"start": window["window_start_unix"], "end": window["window_end_unix"]}
            parts.setdefault(station, []).append({**sums, **time, "numbers": sums["numeric_count"]})
    return [_joined(station, own) for station, own in sorted(parts.items())]


def _joined(station: str, parts: Sequence[dict[str, Any]]) -> StationValues:
    numbers = sum(part["numbers"] for part in parts)
    known = [part for part in parts if part["numbers"]]
    tally: Counter[str] = Counter()
    for part in parts:
        tally.update(part.get("tally") or {})
    return StationValues(
        station,
        count=sum(part["count"] for part in parts),
        mean=sum(part["sum"] for part in known) / numbers if numbers else None,
        min=min((part["min"] for part in known), default=None),
        max=max((part["max"] for part in known), default=None),
        trend=course(parts),
        tally=dict(tally),
    )


def mark_different(stations: Sequence[StationValues]) -> None:
    """Mark the stations whose mean is far from that of the others. The middle does not follow a single outlier."""
    means = {one.station: one.mean for one in stations if one.mean is not None}
    if len(means) < PEERS:
        return
    middle = median(means.values())
    usual = _NORMAL * median(abs(mean - middle) for mean in means.values())
    usual = max(usual, abs(middle) * _LEAST_SHARE / FAR)
    for one in stations:
        one.differs = one.mean is not None and usual > 0 and abs(one.mean - middle) / usual > FAR


def compared(found: Iterable[tuple[MetricInfo, Sequence[Mapping[str, Any]]]]) -> list[dict[str, Any]]:
    """Return one group for each processor and version that measures the metric, with its stations.

    Only stations of one group are measured in the same way, so only they are held against each other.
    """
    groups = []
    for metric, windows in found:
        stations = values_by_station(windows)
        mark_different(stations)
        means = [one.mean for one in stations if one.mean is not None]
        groups.append(
            {
                "processor_name": metric.processor_name,
                "processor_version": metric.processor_version,
                "metric_name": metric.metric_name,
                "aggregation_types": metric.aggregation_types,
                "middle": median(means) if means else None,
                "stations": [asdict(one) for one in stations],
                "without_station": sum(1 for window in windows if not window.get("stations")),
            }
        )
    return groups
