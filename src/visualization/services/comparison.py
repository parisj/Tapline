"""The same metric at every folder, on one scale, and the folders that differ from the others."""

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
_LEAST_SHARE = 0.02  # of the middle: when all folders agree to the last digit, a tiny difference is none


@dataclass
class FolderValues:
    """What one folder measured in a period."""

    folder: str
    count: int = 0
    mean: float | None = None
    min: float | None = None
    max: float | None = None
    trend: list[dict[str, Any]] = field(default_factory=list)
    tally: dict[str, int] = field(default_factory=dict)
    differs: bool = False  # from the folders with the same processor


def values_by_folder(windows: Iterable[Mapping[str, Any]]) -> list[FolderValues]:
    """Join the windows of a metric for each folder, the folders in the order of their names."""
    parts: dict[str, list[dict[str, Any]]] = {}
    for window in windows:
        for folder, sums in (window.get("folders") or {}).items():
            time = {"start": window["window_start_unix"], "end": window["window_end_unix"]}
            parts.setdefault(folder, []).append({**sums, **time, "numbers": sums["numeric_count"]})
    return [_joined(folder, own) for folder, own in sorted(parts.items())]


def _joined(folder: str, parts: Sequence[dict[str, Any]]) -> FolderValues:
    numbers = sum(part["numbers"] for part in parts)
    known = [part for part in parts if part["numbers"]]
    tally: Counter[str] = Counter()
    for part in parts:
        tally.update(part.get("tally") or {})
    return FolderValues(
        folder,
        count=sum(part["count"] for part in parts),
        mean=sum(part["sum"] for part in known) / numbers if numbers else None,
        min=min((part["min"] for part in known), default=None),
        max=max((part["max"] for part in known), default=None),
        trend=course(parts),
        tally=dict(tally),
    )


def mark_different(folders: Sequence[FolderValues]) -> None:
    """Mark the folders whose mean is far from that of the others. The middle does not follow a single outlier."""
    means = {one.folder: one.mean for one in folders if one.mean is not None}
    if len(means) < PEERS:
        return
    middle = median(means.values())
    usual = _NORMAL * median(abs(mean - middle) for mean in means.values())
    usual = max(usual, abs(middle) * _LEAST_SHARE / FAR)
    for one in folders:
        one.differs = one.mean is not None and usual > 0 and abs(one.mean - middle) / usual > FAR


def compared(found: Iterable[tuple[MetricInfo, Sequence[Mapping[str, Any]]]]) -> list[dict[str, Any]]:
    """Return one group for each processor and version that measures the metric, with its folders.

    Only folders of one group are measured in the same way, so only they are held against each other.
    """
    groups = []
    for metric, windows in found:
        folders = values_by_folder(windows)
        mark_different(folders)
        means = [one.mean for one in folders if one.mean is not None]
        groups.append(
            {
                "processor_name": metric.processor_name,
                "processor_version": metric.processor_version,
                "metric_name": metric.metric_name,
                "aggregation_types": metric.aggregation_types,
                "middle": median(means) if means else None,
                "folders": [asdict(one) for one in folders],
                "without_folder": sum(1 for window in windows if not window.get("folders")),
            }
        )
    return groups
