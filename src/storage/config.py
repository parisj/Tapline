"""MinIO configuration loader."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from src.config.base import get_section, load_toml
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from pathlib import Path

logger = get_logger("pipeline.storage.config")


@dataclass(frozen=True)
class MinioConfig:
    """MinIO configuration settings."""

    # Connection settings
    endpoint: str
    access_key: str
    secret_key: str = field(repr=False)
    secure: bool
    region: str

    # Bucket names
    bucket_artifacts: str
    bucket_inputs: str
    bucket_aggregates: str
    bucket_metric_values: str

    # Storage settings
    path_prefix_length: int
    max_object_size: int
    max_retries: int
    retry_delay_sec: float

    # Lifecycle settings
    artifacts_retention_days: int
    inputs_retention_days: int
    aggregates_retention_days: int

    # Connection timeouts (in seconds)
    connect_timeout: float
    read_timeout: float

    metric_values_retention_days: int = 0
    bucket_audit: str = "audit"


def load_minio_config(path: Path) -> MinioConfig:
    """Load MinIO configuration from TOML file."""
    doc = load_toml(path)

    connection = get_section(doc, "connection")
    buckets = get_section(doc, "buckets")
    storage = get_section(doc, "storage")
    retention = get_section(doc, "retention")
    _warn_of_unused(get_section(doc, "lifecycle"))

    # Load credentials from environment variables (preferred) or config file
    # Environment variables take precedence for security
    endpoint = os.environ.get("MINIO_ENDPOINT") or connection.get("endpoint", "localhost:9000")
    access_key = os.environ.get("MINIO_ACCESS_KEY") or connection.get("access_key", "")
    secret_key = os.environ.get("MINIO_SECRET_KEY") or connection.get("secret_key", "")

    # Validate that credentials are provided
    if not access_key or not secret_key:
        msg = "MinIO credentials not configured. Set MINIO_ACCESS_KEY and MINIO_SECRET_KEY environment variables."
        raise ValueError(msg)

    return MinioConfig(
        # Connection - environment variables take precedence
        endpoint=endpoint,
        access_key=access_key,
        secret_key=secret_key,
        secure=connection.get("secure", False),
        region=connection.get("region", "us-east-1"),
        # Buckets
        bucket_artifacts=buckets.get("artifacts", "artifacts"),
        bucket_inputs=buckets.get("inputs", "inputs"),
        bucket_aggregates=buckets.get("aggregates", "aggregates"),
        bucket_metric_values=buckets.get("metric_values", "metric-values"),
        bucket_audit=buckets.get("audit", "audit"),
        # Storage
        path_prefix_length=storage.get("path_prefix_length", 4),
        max_object_size=storage.get("max_object_size", 104857600),
        max_retries=storage.get("max_retries", 3),
        retry_delay_sec=storage.get("retry_delay_sec", 0.5),
        # Retention
        artifacts_retention_days=retention.get("artifacts_days", 0),
        inputs_retention_days=retention.get("inputs_days", 0),
        aggregates_retention_days=retention.get("aggregates_days", 0),
        metric_values_retention_days=retention.get("metric_values_days", 0),
        # Connection timeouts
        connect_timeout=float(connection.get("connect_timeout", 10.0)),
        read_timeout=float(connection.get("read_timeout", 30.0)),
    )


def _warn_of_unused(lifecycle: dict[str, Any]) -> None:
    """Say that the section of earlier versions has no effect.

    They shipped it with 30 and 90 days and never applied it. A file that still has it must not begin to delete.
    """
    if any(lifecycle.values()):
        logger.warning(
            "[lifecycle] in minio.toml is not applied, everything is kept. To let the storage delete old objects, "
            "write the numbers of days into [retention]"
        )
