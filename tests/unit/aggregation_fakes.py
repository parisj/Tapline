"""Hand-written stand-ins for the clock, MinIO and Kafka, shared by the aggregation tests."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import urllib3


class FakeClock:
    """Wall clock that moves only when told to; starts at 12:00:00."""

    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class FakeStorage:
    """In-memory MinIO that can be switched off."""

    def __init__(self) -> None:
        self.buckets = {"aggregates": "custom-aggregates", "metric-values": "custom-metric-values"}
        self.objects: dict[tuple[str, str], bytes] = {}
        self.down = False
        self.writes_until_down: int | None = None

    def _write(self, bucket: str, key: str, data: bytes) -> None:
        if self.writes_until_down is not None:
            self.down = self.down or self.writes_until_down == 0
            self.writes_until_down -= 1
        if self.down:
            msg = "connection refused"
            raise urllib3.exceptions.ProtocolError(msg)
        self.objects[bucket, key] = data

    def store(self, data: bytes, bucket: str, *, mime: str) -> SimpleNamespace:
        key = hashlib.sha256(data).hexdigest()
        self._write(bucket, key, data)
        return SimpleNamespace(full_path=f"{bucket}/{key}")

    def store_with_key(self, data: bytes, bucket: str, key: str, *, mime: str) -> None:
        self._write(bucket, key, data)

    def recover(self) -> None:
        self.down = False
        self.writes_until_down = None

    @property
    def documents(self) -> list[dict[str, Any]]:
        return [json.loads(data) for data in self.objects.values()]

    @property
    def values(self) -> list[Any]:
        """All stored measurements, sorted; a measurement stored twice shows up twice."""
        return sorted(value for document in self.documents for value in document["values"])


def metric_payload(value: Any, metric_name: str = "score") -> dict[str, Any]:
    return {
        "processor_name": "probe",
        "processor_version": "1.0.0",
        "metric_name": metric_name,
        "value": value,
        "aggregation_mask": 1,
    }
