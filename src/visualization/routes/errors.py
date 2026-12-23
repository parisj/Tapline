"""One place that turns a failure into a response the page can explain."""

from __future__ import annotations

from flask import Response, jsonify
from minio.error import MinioException
from urllib3.exceptions import HTTPError

from src.utils.logging import get_logger

logger = get_logger(__name__)


def failure_response(error: Exception, action: str) -> tuple[Response, int]:
    """Log the failure and answer 503 when the storage did not answer, or 500 for a fault of our own."""
    logger.exception("Failed to %s", action)
    storage_is_away = isinstance(error, HTTPError | MinioException | ConnectionError | TimeoutError)
    return jsonify({"error": str(error)}), 503 if storage_is_away else 500
