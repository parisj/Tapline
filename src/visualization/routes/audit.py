"""Audit chain verification routes."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from flask import Blueprint, Response, jsonify

from src.audit.chain import HashChainVerifier
from src.domain.events import EventEnvelope, EventType
from src.utils.logging import get_logger
from src.visualization.constants import MINIO_MAX_OBJECTS
from src.visualization.routes.errors import failure_response

if TYPE_CHECKING:
    from src.storage.minio_service import MinioStorageService
    from src.visualization.services import PrometheusService

logger = get_logger(__name__)

# Type alias for Flask route responses
FlaskResponse = Response | tuple[Response, int]

audit_bp = Blueprint("audit", __name__, url_prefix="/api/audit")

# Services injected via init_blueprint
_storage: MinioStorageService | None = None
_prometheus: PrometheusService | None = None


def init_blueprint(storage: MinioStorageService | None, prometheus: PrometheusService | None = None) -> None:
    """Initialize the blueprint with required services.

    Args:
        storage: MinIO storage service instance
        prometheus: Says how many events were written to Kafka

    """
    global _storage, _prometheus
    _storage = storage
    _prometheus = prometheus


@audit_bp.route("/verify", methods=["GET"])
def verify_audit_chain() -> FlaskResponse:
    """Verify the audit chain integrity.

    Checks that every stored event matches its hash and follows the one before it.
    Returns verification status, event count, and any integrity errors.

    Note: Audit events are currently stored in Kafka (tapline.audit topic)
    but not persisted to MinIO. Full chain verification requires reading
    from Kafka or implementing an audit log consumer.
    """
    if _storage is None:
        return jsonify({"error": "Storage service not initialized"}), 503

    try:
        events: list[EventEnvelope] = []
        errors: list[str] = []
        kafka_audit_count = _get_kafka_audit_count()

        # Check for audit log objects in MinIO aggregates bucket
        _load_audit_events_from_storage(events, errors)

        # Determine chain status
        chain_status, event_count = _verify_chain_status(events, errors, kafka_audit_count)

        return jsonify(
            {
                "status": chain_status,
                "event_count": event_count,
                "kafka_events": kafka_audit_count,
                "stored_events": len(events),
                "errors": errors,
                "verified": chain_status == "valid",
                "message": _get_chain_status_message(chain_status, errors, kafka_audit_count),
            },
        )
    except Exception as e:
        return failure_response(e, "verify the audit chain")


def _bucket(storage: MinioStorageService) -> str:
    return storage.buckets["aggregates"]


def _get_kafka_audit_count() -> int | None:
    """Return how many audit events were written to Kafka, or None when Prometheus cannot say."""
    if _prometheus is None:
        return None
    result = _prometheus.query('sum(tapline_kafka_messages_produced_total{topic="tapline.audit"})')
    if not result.success or result.data.get("status") != "success":
        return None
    rows = result.data["data"]["result"]
    return int(float(rows[0]["value"][1])) if rows else None


def _load_audit_events_from_storage(events: list[EventEnvelope], errors: list[str]) -> None:
    """Load audit events from MinIO storage.

    Args:
        events: List to populate with loaded events
        errors: List to populate with any errors encountered

    """
    if _storage is None:
        return

    audit_objects = list(_storage.list_objects(_bucket(_storage), prefix="audit/", limit=MINIO_MAX_OBJECTS))
    if len(audit_objects) >= MINIO_MAX_OBJECTS:
        errors.append("Too many audit objects to verify them all")
    for obj in audit_objects:
        if isinstance(obj, dict) and obj.get("key"):
            try:
                data = _storage.retrieve_by_key(_bucket(_storage), obj["key"])
                if data:
                    doc = json.loads(data.decode("utf-8"))
                    if "events" in doc:
                        for evt_data in doc["events"]:
                            try:
                                evt = EventEnvelope(
                                    event_id=evt_data.get("event_id", ""),
                                    event_type=EventType(evt_data.get("event_type", "JOB_CREATED")),
                                    source_id=evt_data.get("source_id", ""),
                                    timestamp=evt_data.get("timestamp", ""),
                                    payload=evt_data.get("payload", {}),
                                    content_hash=evt_data.get("content_hash", ""),
                                    prev_hash=evt_data.get("prev_hash"),
                                    signature=evt_data.get("signature"),
                                )
                                events.append(evt)
                            except Exception as e:
                                errors.append(f"Failed to parse event: {e}")
            except Exception as e:
                errors.append(f"Failed to read audit object {obj.get('key')}: {e}")


def _verify_chain_status(
    events: list[EventEnvelope],
    errors: list[str],
    kafka_audit_count: int | None,
) -> tuple[str, int]:
    """Verify the chain and determine status.

    Args:
        events: List of events to verify
        errors: List to populate with verification errors
        kafka_audit_count: Count of events in Kafka, None if unknown

    Returns:
        Tuple of (status string, event count)

    """
    if errors:  # Something could not be read. The rest proves neither that the history is intact nor that it is not.
        return "unknown", len(events)
    if events:
        verifier = HashChainVerifier()
        result = verifier.verify_chain(events)
        errors.extend(result.errors)
        return ("valid" if result.valid else "invalid"), len(events)
    if kafka_audit_count:
        return ("kafka_only", kafka_audit_count)
    return ("no_events", 0)


def _get_chain_status_message(chain_status: str, errors: list[str], kafka_audit_count: int | None) -> str:
    """Get a human-readable message for the chain status.

    Args:
        chain_status: Chain verification status
        errors: List of errors encountered
        kafka_audit_count: Count of events in Kafka, None if unknown

    Returns:
        Human-readable status message

    """
    messages = {
        "valid": "The stored events match their hashes, and none is missing",
        "invalid": f"Audit chain integrity check FAILED - {len(errors)} error(s) found",
        "kafka_only": f"Audit events in Kafka ({kafka_audit_count}) - requires audit consumer",
        "no_events": "No event history is stored",
        "unknown": "Unable to verify audit chain",
    }
    return messages.get(chain_status, "Unknown status")
