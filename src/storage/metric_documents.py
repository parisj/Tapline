"""What identifies the documents of a metric in the storage."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Mapping


class Metric(NamedTuple):
    """What identifies a metric. The names are free text."""

    processor: str
    version: str
    name: str

    @classmethod
    def of(cls, payload: Mapping[str, Any]) -> Metric:
        """Read the names in an event or a document. A name that is not text becomes text, a missing one a default."""
        return cls(
            _text(payload.get("processor_name"), "unknown"),
            _text(payload.get("processor_version"), "0.0.0"),
            _text(payload.get("metric_name"), "unknown"),
        )


def _text(name: object, default: str) -> str:
    return default if name is None else str(name)
