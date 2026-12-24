"""Shared constants and validation functions for the visualization module."""

from __future__ import annotations

import re

# Buckets the API may read (security: prevent bucket enumeration). These are the names used in the code; the names in
# MinIO come from the configuration, through MinioStorageService.buckets.
ALLOWED_BUCKETS = frozenset({"artifacts", "inputs", "aggregates", "metric-values"})

# Rate limiting
CLEANUP_CUTOFF_SECONDS = 300
RATE_LIMIT_TOKENS_PER_SEC = 40.0  # going from file to file with the arrow keys loads four things for each
RATE_LIMIT_BUCKET_CAPACITY = 400  # a list of files asks for its pictures at once, and more than one page can be open

# Pagination limits
DEFAULT_LIST_LIMIT = 1000
DEFAULT_TASK_LIMIT = 50
MAX_TASK_LIMIT = 200
DEFAULT_ARTIFACT_LIMIT = 100
MAX_ARTIFACT_LIMIT = 1000

# MinIO
MINIO_MAX_OBJECTS = 10000

# Time ranges
MAX_TIME_RANGE_MINUTES = 43200  # 30 days

# Input validation patterns
# Processors choose names and versions freely. A name is only compared with stored names, never used as a path.
METRIC_NAME_PATTERN = re.compile(r"^[^\x00-\x1f\x7f]{1,200}$")
ALGORITHM_NAME_PATTERN = METRIC_NAME_PATTERN
VERSION_PATTERN = METRIC_NAME_PATTERN
TASK_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

# MIME type mapping
EXTENSION_TO_MIME = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "json": "application/json",
    "npz": "application/x-npz",
    "csv": "text/csv",
    "txt": "text/plain",
    "html": "text/html",
}


def validate_metric_name(name: str) -> bool:
    """Validate metric name format.

    Args:
        name: Metric name to validate

    Returns:
        True if valid, False otherwise

    """
    return bool(METRIC_NAME_PATTERN.match(name))


def validate_algorithm_name(name: str) -> bool:
    """Validate algorithm name format.

    Args:
        name: Algorithm name to validate

    Returns:
        True if valid, False otherwise

    """
    return bool(ALGORITHM_NAME_PATTERN.match(name))


def validate_version(version: str) -> bool:
    """Validate version string format.

    Args:
        version: Version string to validate

    Returns:
        True if valid, False otherwise

    """
    return bool(VERSION_PATTERN.match(version))


def validate_task_id(task_id: str) -> bool:
    """Validate task ID format.

    Args:
        task_id: Task ID to validate

    Returns:
        True if valid, False otherwise

    """
    return bool(TASK_ID_PATTERN.match(task_id))


def get_mime_from_extension(filename: str) -> str:
    """Get MIME type from filename extension.

    Args:
        filename: Filename with extension

    Returns:
        MIME type string

    """
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return EXTENSION_TO_MIME.get(ext, "application/octet-stream")
