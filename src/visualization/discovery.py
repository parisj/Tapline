"""Discovery service for enumerating directories, algorithms, and metrics."""

from __future__ import annotations

import json
import threading
import time as time_module
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from minio.error import S3Error

from src.domain.evaluation import mask_to_kind_names
from src.utils.logging import get_logger
from src.visualization.constants import MINIO_MAX_OBJECTS, get_mime_from_extension
from src.visualization.course import course

if TYPE_CHECKING:
    from pathlib import Path

    from src.config.loader import RuntimeConfig
    from src.dispatch.routes import LoadedRoute
    from src.storage.minio_service import MinioStorageService

logger = get_logger(__name__)


@dataclass(frozen=True)
class DirectoryInfo:
    """Information about a configured directory."""

    key: str
    path: Path


@dataclass(frozen=True)
class AlgorithmInfo:
    """Information about an algorithm assignment."""

    name: str
    version: str
    settings_path: str


@dataclass
class MetricInfo:
    """Information about a discovered metric."""

    metric_name: str
    processor_name: str
    processor_version: str
    aggregation_mask: int
    aggregation_types: list[str] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)
    artifact_key: str | None = None

    def __post_init__(self) -> None:
        if not self.aggregation_types:
            self.aggregation_types = list(mask_to_kind_names(self.aggregation_mask))


class DiscoveryService:
    """Service for discovering available directories, algorithms, and metrics.

    Reads configuration files and queries MinIO to enumerate what data
    is available for visualization.
    """

    def __init__(
        self,
        runtime_config: RuntimeConfig,
        routes: dict[str, LoadedRoute],
        storage: MinioStorageService,
    ) -> None:
        self._runtime_config = runtime_config
        self._routes = routes
        self._storage = storage
        self._metrics_cache: dict[str, list[MetricInfo]] = {}
        self._artifact_cache: dict[str, dict[str, Any]] = {}
        self._artifact_lock = threading.Lock()
        self._complete: dict[str, bool] = {}

    def list_directories(self) -> list[DirectoryInfo]:
        """Return all configured directories from pipeline.toml."""
        return [DirectoryInfo(key=key, path=path) for key, path in self._runtime_config.directories.items()]

    def get_algorithm_for_directory(self, directory_key: str) -> AlgorithmInfo | None:
        """Look up algorithm + version from routes.toml for a directory."""
        route = self._routes.get(directory_key)
        if route is None:
            return None
        return AlgorithmInfo(
            name=route.algorithm,
            version=route.version,
            settings_path=route.settings_relpath,
        )

    def list_algorithms(self) -> list[AlgorithmInfo]:
        """Return all unique algorithms from routes."""
        seen: set[tuple[str, str]] = set()
        algorithms: list[AlgorithmInfo] = []
        for route in self._routes.values():
            key = (route.algorithm, route.version)
            if key not in seen:
                seen.add(key)
                algorithms.append(
                    AlgorithmInfo(
                        name=route.algorithm,
                        version=route.version,
                        settings_path=route.settings_relpath,
                    ),
                )
        return algorithms

    def discover_metrics_from_minio(
        self,
        processor_name: str | None = None,
        processor_version: str | None = None,
        *,
        refresh: bool = False,
        time_range_minutes: int | None = None,
    ) -> list[MetricInfo]:
        """Combine the stored windows of each metric into one entry.

        Args:
            processor_name: Filter by processor name (optional)
            processor_version: Filter by processor version (optional)
            refresh: Read the storage again instead of using the cached answer
            time_range_minutes: Only include windows that ended within the last N minutes

        Returns:
            One MetricInfo per processor, version and metric name

        """
        cache_key = f"{processor_name or '*'}|{processor_version or '*'}|{time_range_minutes or '*'}"
        if not refresh and cache_key in self._metrics_cache:
            return self._metrics_cache[cache_key]

        metrics: dict[tuple[str, str, str], MetricInfo] = {}
        windows: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for key, doc in self._documents("aggregates", time_range_minutes):
            identity = (doc.get("processor_name", ""), doc.get("processor_version", ""), doc.get("metric_name", ""))
            name, version, metric_name = identity
            if not metric_name or (processor_name and name != processor_name):
                continue
            if processor_version and version != processor_version:
                continue
            if identity not in metrics:
                metrics[identity] = MetricInfo(
                    metric_name=metric_name,
                    processor_name=name,
                    processor_version=version,
                    aggregation_mask=doc.get("aggregation_mask", 0),
                    summary={
                        "count": 0,
                        "numeric_count": 0,
                        "sum": None,
                        "avg": None,
                        "min": None,
                        "max": None,
                    },
                )
            metrics[identity].artifact_key = key
            _merge_summary(metrics[identity].summary, doc.get("summary", {}))
            windows.setdefault(identity, []).append(_window(doc))

        for identity, metric in metrics.items():
            metric.summary["trend"] = course(windows[identity])
        found = list(metrics.values())
        self._metrics_cache[cache_key] = found
        return found

    def get_metric_artifact(self, metric: MetricInfo) -> dict[str, Any] | None:
        """Retrieve the full aggregate document for a metric.

        Args:
            metric: MetricInfo with artifact_key

        Returns:
            Parsed JSON document or None if not found

        """
        if not metric.artifact_key:
            return None

        try:
            bucket = self._storage.buckets["aggregates"]
            data = self._storage.retrieve_by_key(bucket, metric.artifact_key)
            result: dict[str, Any] = json.loads(data.decode("utf-8"))
            return result
        except Exception as e:
            logger.warning("Failed to retrieve metric artifact: %s", e)
            return None

    def get_metric_values_with_meta(
        self,
        processor_name: str,
        processor_version: str,
        metric_name: str,
        time_range_minutes: int | None = None,
    ) -> dict[str, Any]:
        """Return the raw values of one metric in time order.

        The collector writes values to the metric-values bucket and the aggregator writes the same values into its
        aggregates. Only one of the two is read, otherwise every value would count twice.

        Returns:
            Dict with 'values', 'aggregation_mask', and 'meta' keys

        """
        wanted = (processor_name, processor_version, metric_name)
        for bucket in ("metric-values", "aggregates"):
            values: list[Any] = []
            aggregation_mask = 0
            meta: dict[str, Any] | None = None
            for _, doc in self._documents(bucket, time_range_minutes):
                if (doc.get("processor_name"), doc.get("processor_version"), doc.get("metric_name")) != wanted:
                    continue
                values.extend(doc.get("values", []))
                aggregation_mask = aggregation_mask or doc.get("aggregation_mask", 0)
                meta = meta or doc.get("meta")
            if values:
                return {"values": values, "aggregation_mask": aggregation_mask, "meta": meta}
        return {"values": [], "aggregation_mask": 0, "meta": None}

    def _documents(self, bucket: str, time_range_minutes: int | None) -> list[tuple[str, dict[str, Any]]]:
        """Read the JSON documents of a bucket, oldest window first. Unreadable documents are skipped."""
        bucket_name = self._storage.buckets[bucket]
        cutoff = None if time_range_minutes is None else time_module.time() - time_range_minutes * 60
        documents: list[tuple[str, dict[str, Any]]] = []
        objects = self._storage.list_objects(bucket_name, prefix="", limit=MINIO_MAX_OBJECTS)
        self._complete[bucket] = len(objects) < MINIO_MAX_OBJECTS
        for obj in objects:
            try:
                doc = json.loads(self._storage.retrieve_by_key(bucket_name, obj["key"]))
            except (ValueError, FileNotFoundError) as error:
                logger.warning("Skipped unreadable document %s/%s: %s", bucket_name, obj["key"], error)
                continue
            if not isinstance(doc, dict):
                logger.warning("Skipped document %s/%s: not an object", bucket_name, obj["key"])
                continue
            window_end = doc.get("window_end_unix")
            if cutoff is None or window_end is None or window_end >= cutoff:
                documents.append((obj["key"], doc))
        return sorted(documents, key=lambda item: item[1].get("window_start_unix") or 0)

    def clear_cache(self) -> None:
        """Clear the metrics discovery cache."""
        self._metrics_cache.clear()

    def list_recent_tasks(
        self,
        processor_name: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List tasks that stored artifacts, most recent first.

        A task that failed or produced no artifact leaves nothing in the storage and cannot appear here.

        Args:
            processor_name: Filter by processor name (optional)
            limit: Maximum number of tasks to return
            offset: Number of tasks to skip for pagination

        """
        return self._tasks(processor_name)[offset : offset + limit]

    def list_latest_tasks(self) -> list[dict[str, Any]]:
        """Return the most recent task of every processor, whatever the others did since."""
        latest: dict[str, dict[str, Any]] = {}
        for task in self._tasks():
            latest.setdefault(task["processor_name"], task)
        return list(latest.values())

    def _tasks(self, processor_name: str | None = None) -> list[dict[str, Any]]:
        """Group the stored artifacts by task, most recent first."""
        tasks: dict[str, dict[str, Any]] = {}
        for artifact in self._artifacts():
            if processor_name and artifact["processor_name"] != processor_name:
                continue
            task = tasks.setdefault(
                artifact["task_id"],
                {
                    "task_id": artifact["task_id"],
                    "processor_name": artifact["processor_name"],
                    "processor_version": artifact["processor_version"],
                    "artifacts": [],
                    "status": "completed",
                    "timestamp": artifact["last_modified"],
                },
            )
            task["artifacts"].append({key: artifact[key] for key in ("name", "key", "bucket", "size", "mime")})
            task["timestamp"] = max(task["timestamp"] or "", artifact["last_modified"] or "") or None

        return sorted(tasks.values(), key=lambda task: task["timestamp"] or "", reverse=True)

    def list_task_artifacts(self, task_id: str) -> list[dict[str, Any]]:
        """List the artifacts of one task with name, key, size and MIME type."""
        fields = ("name", "key", "bucket", "size", "mime", "last_modified")
        return [{key: item[key] for key in fields} for item in self._artifacts() if item["task_id"] == task_id]

    def _artifacts(self) -> list[dict[str, Any]]:
        """Describe every stored artifact that belongs to a task.

        Listing a bucket does not return metadata, so each object costs one more request. An object never changes
        under its key, so that request is made once per object.
        """
        bucket = "artifacts"
        with self._artifact_lock:  # Requests that arrive together must not all read everything.
            keys = [
                obj["key"]
                for obj in self._storage.list_objects(self._storage.buckets[bucket], prefix="", limit=MINIO_MAX_OBJECTS)
            ]
            self._complete["artifacts"] = len(keys) < MINIO_MAX_OBJECTS
            known = self._artifact_cache
            self._artifact_cache = {key: known.get(key) or self._describe_artifact(bucket, key) for key in keys}
            return [artifact for artifact in self._artifact_cache.values() if artifact.get("task_id")]

    def is_complete(self, bucket: str) -> bool:
        """False when the last reading of a bucket stopped at the limit, so that something is missing."""
        return self._complete.get(bucket, True)

    def _describe_artifact(self, bucket: str, key: str) -> dict[str, Any]:
        try:
            stat = self._storage._client.stat_object(self._storage.buckets[bucket], key)
        except S3Error as error:
            if error.code != "NoSuchKey":  # Deleted since the listing. Anything else is a real failure.
                raise
            return {}
        metadata = stat.metadata or {}
        name = metadata.get("x-amz-meta-name", key.split("/")[-1])
        return {
            "task_id": metadata.get("x-amz-meta-task_id", ""),
            "name": name,
            "key": key,
            "bucket": bucket,
            "processor_name": metadata.get("x-amz-meta-processor_name", ""),
            "processor_version": metadata.get("x-amz-meta-processor_version", ""),
            "mime": stat.content_type or self._guess_mime_type(name),
            "size": stat.size,
            "last_modified": stat.last_modified.isoformat() if stat.last_modified else None,
        }

    def _guess_mime_type(self, filename: str) -> str:
        """Guess MIME type from filename extension.

        Args:
            filename: Artifact filename

        Returns:
            MIME type string

        """
        return get_mime_from_extension(filename)


def _window(document: dict[str, Any]) -> dict[str, Any]:
    """Return what the course of a metric needs of one document. A window without a sum has no numbers in it."""
    summary = document.get("summary", {})
    numbers = summary.get("numeric_count", summary.get("count")) or 0
    is_known = None not in (summary.get("sum"), summary.get("min"), summary.get("max"))
    return {
        "start": document.get("window_start_unix"),
        "end": document.get("window_end_unix"),
        "numbers": numbers if is_known else 0,
        "sum": summary.get("sum"),
        "min": summary.get("min"),
        "max": summary.get("max"),
    }


def _merge_summary(total: dict[str, Any], window: dict[str, Any]) -> None:
    """Add one window to a running summary.

    ``count`` covers all values, the statistics only the numbers among them. The writer puts 0 into the sum of a
    window without numbers, so ``numeric_count`` decides whether there is a sum at all.
    """
    total["count"] += window.get("count") or 0
    numbers = window.get("numeric_count", window.get("count")) or 0
    if numbers == 0:
        return
    total["numeric_count"] += numbers
    for key, choose in (("sum", sum), ("min", min), ("max", max)):
        known = [value for value in (total[key], window.get(key)) if value is not None]
        total[key] = choose(known) if known else None
    if total["sum"] is not None:
        total["avg"] = total["sum"] / total["numeric_count"]
