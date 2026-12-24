"""Whether the stored history of events is complete and unchanged."""

from __future__ import annotations

from typing import TYPE_CHECKING

from flask import Blueprint, Response, jsonify

from src.audit.check import LogCheck
from src.utils.logging import get_logger
from src.visualization.routes.errors import failure_response

if TYPE_CHECKING:
    from src.storage.minio_service import MinioStorageService
    from src.visualization.services import PrometheusService

logger = get_logger(__name__)

# Type alias for Flask route responses
FlaskResponse = Response | tuple[Response, int]

audit_bp = Blueprint("audit", __name__, url_prefix="/api/audit")

MESSAGES = {
    "valid": "The stored events match their hashes, and none is missing",
    "invalid": "The stored history was changed or is damaged",
    "incomplete": "The stored events are unchanged, but some were deleted in Kafka before they were stored",
    "checking": "The stored history is being checked. Nothing wrong was found so far",
    "kafka_only": "Events are in Kafka and not stored yet",
    "no_events": "No event history is stored",
}

# Services injected via init_blueprint
_check: LogCheck | None = None
_prometheus: PrometheusService | None = None


def init_blueprint(
    storage: MinioStorageService | None,
    prometheus: PrometheusService | None = None,
    check: LogCheck | None = None,
) -> None:
    """Initialize the blueprint with required services.

    Args:
        storage: MinIO storage service instance
        prometheus: Says how many events were written to Kafka
        check: The check the page Security uses, so that nothing is read twice

    """
    global _check, _prometheus
    _check = check or (LogCheck(storage) if storage is not None else None)
    _prometheus = prometheus


@audit_bp.route("/verify", methods=["GET"])
def verify_audit_chain() -> FlaskResponse:
    """Check the stored history: what is new since the last request, and how everything fits together.

    A large history takes several requests, and is not called valid before all of it was checked.
    """
    if _check is None:
        return jsonify({"error": "Storage service not initialized"}), 503

    try:
        result = _check.run()
        in_kafka = _get_kafka_audit_count()
        status = "kafka_only" if result.status == "no_events" and in_kafka else result.status
        return jsonify(
            {
                "status": status,
                "verified": status == "valid",
                "message": MESSAGES[status],
                "errors": result.problems,
                "event_count": result.events,
                "old_events": result.old_events,
                "missing_events": result.missing_events,
                "waiting_objects": result.waiting,
                "newest_at": result.newest_at,
                "kafka_events": in_kafka,
            },
        )
    except Exception as e:
        return failure_response(e, "verify the audit chain")


def _get_kafka_audit_count() -> int | None:
    """Return how many audit events were written to Kafka, or None when Prometheus cannot say."""
    if _prometheus is None:
        return None
    result = _prometheus.query('sum(tapline_kafka_messages_produced_total{topic="tapline.audit"})')
    if not result.success or result.data.get("status") != "success":
        return None
    rows = result.data["data"]["result"]
    return int(float(rows[0]["value"][1])) if rows else None
