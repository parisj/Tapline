"""Event models for Kafka-based event streaming.

Events are the core unit of communication in the streaming architecture.
Each event is wrapped in an EventEnvelope that provides:
- Unique identification (event_id)
- Ordering guarantees (source_id for partition key)
- Audit trail (content_hash over all fields; the chain is made in src/audit, where events are stored)
- Future extensibility (signature field for PKI)
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import Enum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping

# What content_hash covers. Events without a hash_version are from version 0.1.0.
HASH_OF_PAYLOAD = 1
HASH_VERSION = 2  # every field of the event but the hash itself


class EventType(str, Enum):
    """Event types for the Tapline streaming pipeline."""

    # Task lifecycle events
    TASK_CREATED = "TASK_CREATED"
    TASK_STARTED = "TASK_STARTED"
    TASK_COMPLETED = "TASK_COMPLETED"
    TASK_FAILED = "TASK_FAILED"

    # Result events
    RESULT_PRODUCED = "RESULT_PRODUCED"
    METRIC_EMITTED = "METRIC_EMITTED"

    # Aggregation events
    AGGREGATE_COMPUTED = "AGGREGATE_COMPUTED"
    ARTIFACT_STORED = "ARTIFACT_STORED"


# Backwards compatibility aliases (deprecated)
JOB_CREATED = EventType.TASK_CREATED
JOB_STARTED = EventType.TASK_STARTED
JOB_COMPLETED = EventType.TASK_COMPLETED
JOB_FAILED = EventType.TASK_FAILED


@dataclass(frozen=True)
class EventEnvelope:
    """Immutable event envelope with a hash.

    The envelope wraps event payloads with metadata for:
    - Identification: event_id (UUID), event_type
    - Ordering: source_id (partition key), timestamp
    - Audit: content_hash over all other fields, signature (future PKI)

    prev_hash is only set in events of version 0.1.0. A producer cannot know which event comes before its own when
    several publish at once, so the events are linked where they are stored (src/audit).
    """

    event_id: str
    event_type: EventType
    source_id: str
    timestamp: datetime
    payload: dict[str, Any]
    content_hash: str
    prev_hash: str | None = None
    signature: str | None = None
    hash_version: int = HASH_VERSION

    @classmethod
    def create(
        cls,
        event_type: EventType,
        source_id: str,
        payload: dict[str, Any],
        prev_hash: str | None = None,
        timestamp: datetime | None = None,
    ) -> EventEnvelope:
        """Factory method to create a new event with computed hash.

        Args:
            event_type: Type of event (from EventType enum)
            source_id: Partition key for ordering guarantees
            payload: Event data (must be JSON-serializable)
            prev_hash: Hash of the previous event, as version 0.1.0 set it
            timestamp: Event timestamp (defaults to now UTC)

        Returns:
            New EventEnvelope with computed content_hash

        """
        if timestamp is None:
            timestamp = datetime.now(UTC)

        event = cls(
            event_id=str(uuid.uuid4()),
            event_type=event_type,
            source_id=source_id,
            timestamp=timestamp,
            payload=payload,
            content_hash="",
            prev_hash=prev_hash,
        )
        return replace(event, content_hash=compute_event_hash(event.to_dict()))

    def to_dict(self) -> dict[str, Any]:
        """Serialize to dictionary for Kafka/JSON."""
        return {
            "event_id": self.event_id,
            "event_type": self.event_type.value,
            "source_id": self.source_id,
            "timestamp": self.timestamp.isoformat(),
            "payload": self.payload,
            "content_hash": self.content_hash,
            "prev_hash": self.prev_hash,
            "signature": self.signature,
            "hash_version": self.hash_version,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EventEnvelope:
        """Deserialize from dictionary."""
        event_type_value = data["event_type"]
        # Handle backwards compatibility for old JOB_* event types
        event_type_map = {
            "JOB_CREATED": EventType.TASK_CREATED,
            "JOB_STARTED": EventType.TASK_STARTED,
            "JOB_COMPLETED": EventType.TASK_COMPLETED,
            "JOB_FAILED": EventType.TASK_FAILED,
        }
        event_type = event_type_map.get(event_type_value) or EventType(event_type_value)

        return cls(
            event_id=data["event_id"],
            event_type=event_type,
            source_id=data["source_id"],
            timestamp=datetime.fromisoformat(data["timestamp"]),
            payload=data["payload"],
            content_hash=data["content_hash"],
            prev_hash=data.get("prev_hash"),
            signature=data.get("signature"),
            hash_version=data.get("hash_version", HASH_OF_PAYLOAD),
        )

    def to_json(self) -> str:
        """Serialize to JSON string."""
        return json.dumps(self.to_dict(), default=str)

    @classmethod
    def from_json(cls, json_str: str) -> EventEnvelope:
        """Deserialize from JSON string."""
        return cls.from_dict(json.loads(json_str))


def compute_event_hash(event: Mapping[str, Any]) -> str:
    """Compute the SHA-256 hash over every field of an event, as ``to_dict`` returns it, but the hash itself.

    A field that is added counts too.
    """
    others = {name: value for name, value in event.items() if name != "content_hash"}
    # Written and read once, so that the sender and the reader hash the same: JSON turns keys into texts, for example.
    return _hash(json.loads(json.dumps(others, default=str)))


def compute_content_hash(payload: dict[str, Any]) -> str:
    """Compute the hash as version 0.1.0 did, over the payload only. Needed to check events from that time."""
    return _hash(payload)


def _hash(value: Any) -> str:  # noqa: ANN401  anything JSON can hold
    canonical = json.dumps(value, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# Payload factory functions for common event types


def task_created_payload(
    task_id: str,
    directory_key: str,
    path: str,
    fingerprint: str,
    file_hash: str | None = None,
) -> dict[str, Any]:
    """Create payload for TASK_CREATED event."""
    return {
        "task_id": task_id,
        "directory_key": directory_key,
        "path": path,
        "fingerprint": fingerprint,
        "file_hash": file_hash,
    }


def task_started_payload(task_id: str, processor_name: str, processor_version: str) -> dict[str, Any]:
    """Create payload for TASK_STARTED event."""
    return {
        "task_id": task_id,
        "processor_name": processor_name,
        "processor_version": processor_version,
    }


def task_completed_payload(
    task_id: str,
    processor_name: str,
    processor_version: str,
    duration_ms: float,
) -> dict[str, Any]:
    """Create payload for TASK_COMPLETED event."""
    return {
        "task_id": task_id,
        "processor_name": processor_name,
        "processor_version": processor_version,
        "duration_ms": duration_ms,
    }


def task_failed_payload(
    task_id: str,
    processor_name: str | None,
    processor_version: str | None,
    error: str,
    error_type: str | None = None,
) -> dict[str, Any]:
    """Create payload for TASK_FAILED event."""
    return {
        "task_id": task_id,
        "processor_name": processor_name,
        "processor_version": processor_version,
        "error": error,
        "error_type": error_type,
    }


def result_produced_payload(
    task_id: str,
    processor_name: str,
    processor_version: str,
    metric_count: int,
    artifact_refs: list[str],
) -> dict[str, Any]:
    """Create payload for RESULT_PRODUCED event."""
    return {
        "task_id": task_id,
        "processor_name": processor_name,
        "processor_version": processor_version,
        "metric_count": metric_count,
        "artifact_refs": artifact_refs,
    }


def metric_emitted_payload(
    task_id: str,
    processor_name: str,
    processor_version: str,
    metric_name: str,
    value: float | str | dict[str, Any] | bool | None,
    aggregation_mask: int,
    meta: dict[str, Any] | None = None,
    directory_key: str | None = None,
) -> dict[str, Any]:
    """Create payload for METRIC_EMITTED event. The directory is the station the file came from."""
    return {
        "task_id": task_id,
        "processor_name": processor_name,
        "processor_version": processor_version,
        "metric_name": metric_name,
        "value": value,
        "aggregation_mask": aggregation_mask,
        "meta": meta or {},
        "directory_key": directory_key,
    }


def aggregate_computed_payload(
    processor_name: str,
    processor_version: str,
    metric_name: str,
    aggregation_type: str,
    window_start_unix: float,
    window_end_unix: float,
    summary: dict[str, Any],
    artifact_ref: str | None = None,
) -> dict[str, Any]:
    """Create payload for AGGREGATE_COMPUTED event."""
    return {
        "processor_name": processor_name,
        "processor_version": processor_version,
        "metric_name": metric_name,
        "aggregation_type": aggregation_type,
        "window_start_unix": window_start_unix,
        "window_end_unix": window_end_unix,
        "summary": summary,
        "artifact_ref": artifact_ref,
    }


def artifact_stored_payload(
    content_hash: str,
    bucket: str,
    key: str,
    size: int,
    mime: str,
    source_task_id: str | None = None,
) -> dict[str, Any]:
    """Create payload for ARTIFACT_STORED event."""
    return {
        "content_hash": content_hash,
        "bucket": bucket,
        "key": key,
        "size": size,
        "mime": mime,
        "source_task_id": source_task_id,
    }


# Backwards compatibility aliases (deprecated)
job_created_payload = task_created_payload
job_started_payload = task_started_payload
job_completed_payload = task_completed_payload
job_failed_payload = task_failed_payload
