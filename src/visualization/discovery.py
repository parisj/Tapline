"""Discovery service for enumerating directories, algorithms, and metrics."""

from __future__ import annotations

import json
import math
import threading
import time as time_module
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from minio.error import S3Error

from src.domain.evaluation import mask_to_kind_names
from src.storage.metric_documents import (
    Metric,
    decode_part,
    encode_part,
    facts_in,
    facts_of,
    is_old_folder,
    place_in_time,
)
from src.storage.migration import has_older_results
from src.utils.logging import get_logger
from src.visualization.constants import MINIO_MAX_OBJECTS, get_mime_from_extension
from src.visualization.course import course
from src.visualization.window_listing import WindowListing

if TYPE_CHECKING:
    from collections.abc import Container
    from pathlib import Path

    from src.config.loader import RuntimeConfig
    from src.dispatch.routes import LoadedRoute
    from src.storage.minio_service import MinioStorageService

logger = get_logger(__name__)

# Objects that one answer covers, over all metrics. The newest ones count when there are more.
# A listing of this many takes several seconds, and the page gives up after 20.
MAX_LISTED = 40_000

_READERS = 8  # documents read at the same time
_HOUR_SEC = 3600
_DAY_SEC = 86_400
_CACHED_FACTS = 100_000
_CACHED_VALUES = 1_000_000  # single measurements in memory, up to about 100 MB
_VALUES_KEPT = ("values", "aggregation_mask", "meta", "window_start_unix", "window_end_unix", "folders")
_ARTIFACTS_SECONDS = 10.0  # The names of artifacts have no order, so finding the newest means listing all of them.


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
        # Facts of documents, by key and ETag
        self._facts_cache: dict[tuple[str, str | None], dict[str, Any]] = {}
        self._windows = WindowListing(storage, clock=lambda: time_module.time())
        self._values_cache: dict[tuple[str, str, str], dict[str, Any]] = {}  # by bucket, key and ETag
        self._values_cached = 0
        self._artifacts_listed_at = -math.inf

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
        metric_name: str | None = None,
        refresh: bool = False,
        time_range_minutes: int | None = None,
    ) -> list[MetricInfo]:
        """Combine the stored windows of each metric into one entry.

        Args:
            processor_name: Filter by processor name (optional)
            processor_version: Filter by processor version (optional)
            metric_name: Filter by metric name (optional)
            refresh: Read the storage again instead of using the cached answer
            time_range_minutes: Only include windows that ended within the last N minutes

        Returns:
            One MetricInfo per processor, version and metric name

        """
        cache_key = json.dumps([processor_name, processor_version, metric_name, time_range_minutes])
        if not refresh and cache_key in self._metrics_cache:
            return self._metrics_cache[cache_key]

        bucket = self._storage.buckets["aggregates"]
        prefixes = self._metric_prefixes(bucket, processor_name, processor_version, metric_name)
        with ThreadPoolExecutor(_READERS) as pool:
            newest = pool.map(
                lambda prefix: self._newest_objects(bucket, prefix, time_range_minutes, MAX_LISTED // len(prefixes)),
                prefixes,
            )
            listed = dict(zip(prefixes, newest, strict=True))
        facts, all_read = self._facts(bucket, [obj for objects, _ in listed.values() for obj in objects])

        found: list[MetricInfo] = []
        for prefix, (objects, _) in listed.items():
            windows = [(obj["key"], facts[obj["key"]]) for obj in objects if obj["key"] in facts]
            windows = [(key, known) for key, known in windows if _is_recent(known, time_range_minutes)]
            if windows:
                found.append(self._combine(bucket, prefix, windows))
        self._complete["aggregates"] = all_read and all(is_all for _, is_all in listed.values())
        self._metrics_cache[cache_key] = found
        return found

    def _combine(self, bucket: str, prefix: str, documents: list[tuple[str, dict[str, Any]]]) -> MetricInfo:
        """Add up the documents of one metric, given by key and facts in time order."""
        metric = self._metric_at(bucket, prefix, documents[-1][0])
        summary, windows = _summarize([facts for _, facts in documents])
        return MetricInfo(
            metric_name=metric.name,
            processor_name=metric.processor,
            processor_version=metric.version,
            aggregation_mask=int(next((mask for _, facts in documents if (mask := facts["aggregation_mask"])), 0)),
            summary={**summary, "trend": course(windows)},
            artifact_key=documents[-1][0],
        )

    def _metric_at(self, bucket: str, prefix: str, key: str) -> Metric:
        """Return the names in a prefix. One that was too long for a key is in the document."""
        names = [name for part in prefix.split("/")[:3] if (name := decode_part(part)) is not None]
        if len(names) == len(Metric._fields):
            return Metric(*names)
        return Metric.of(json.loads(self._storage.retrieve_by_key(bucket, key)))

    def _metric_prefixes(self, bucket: str, *names: str | None) -> list[str]:
        """List the metrics that exist by walking down three levels of folders. No object is listed or read.

        A name that is given is not searched for, so asking for one metric costs no request here. Folders of the old
        layout are thousands and hold no metric; see `has_older_results` for them.
        """
        prefixes = [""]
        for name in names:
            if name is not None:
                prefixes = [f"{prefix}{encode_part(name)}/" for prefix in prefixes]
            else:
                prefixes = [
                    f"{prefix}{folder}/"
                    for prefix in prefixes
                    for folder in self._storage.list_folders(bucket, prefix)
                    if not is_old_folder(folder)
                ]
        return prefixes

    def _newest_objects(
        self,
        bucket: str,
        prefix: str,
        minutes: int | None,
        limit: int,
    ) -> tuple[list[dict[str, Any]], bool]:
        """List the documents of one metric in time order, and tell whether that is all of them.

        A key says when a window began, and the time range is about its end. Mostly a window is a minute long, so what
        began up to an hour before the range is enough. If the newest window is longer than that hour, or there is
        none, the listing begins one day before, which is as long as a window can be.

        When there are more documents than the limit, the newest are returned.
        """
        if minutes is None:
            return self._newest_days(bucket, prefix, limit)
        found: list[dict[str, Any]] = []
        for longest in (_HOUR_SEC, _DAY_SEC):
            start = f"{prefix}{place_in_time(_cutoff(minutes) - longest)}"
            found = self._windows.between(bucket, prefix, start)
            if found and self._length_of(bucket, found[-1]) <= longest:
                break
        return found[-limit:], len(found) <= limit

    def _length_of(self, bucket: str, listed: dict[str, Any]) -> float:
        """Return how many seconds the window of a document is long, infinity if it does not say."""
        facts = self._facts(bucket, [listed])[0].get(listed["key"], {})
        start, end = facts.get("window_start_unix"), facts.get("window_end_unix")
        return math.inf if start is None or end is None else end - start

    def _newest_days(self, bucket: str, prefix: str, limit: int) -> tuple[list[dict[str, Any]], bool]:
        """List documents from the last day backwards until the limit is reached.

        The storage lists the oldest first, so days are taken from the end, twice as many each time.
        """
        days = self._storage.list_folders(bucket, prefix)
        found: list[dict[str, Any]] = []
        end, step = len(days), 2
        while end and len(found) <= limit:
            begin = max(0, end - step)
            until = f"{prefix}{days[end]}/" if end < len(days) else None
            found = [*self._windows.between(bucket, prefix, f"{prefix}{days[begin]}/", until), *found]
            end, step = begin, step * 2
        return found[-limit:], end == 0 and len(found) <= limit

    def _facts(self, bucket: str, objects: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], bool]:
        """Return the facts of documents by key, and whether all are known.

        MinIO lists them. Another storage does not, so each document is read, once as long as it does not change.
        """
        facts: dict[str, dict[str, Any]] = {}
        unknown: list[dict[str, Any]] = []
        for obj in objects:
            place = (obj["key"], obj.get("etag"))
            known = self._facts_cache.get(place) or facts_in(obj["metadata"])
            if known is None:
                unknown.append(obj)
                continue
            facts[obj["key"]] = known
            if place[1]:
                self._facts_cache[place] = known
        chosen = sorted(unknown, key=lambda obj: obj["key"].rsplit("/", 2)[1:])[-MINIO_MAX_OBJECTS:]
        if len(self._facts_cache) + len(chosen) > _CACHED_FACTS:
            self._facts_cache.clear()
        for obj, document in zip(chosen, self._read(bucket, [obj["key"] for obj in chosen]), strict=True):
            if document is not None:
                facts[obj["key"]] = self._facts_cache[obj["key"], obj.get("etag")] = facts_of(document)
        return facts, len(chosen) == len(unknown)

    def _read(self, bucket: str, keys: list[str]) -> list[dict[str, Any] | None]:
        """Read JSON documents. One that is gone or unreadable is None and logged."""

        def read(key: str) -> dict[str, Any] | None:
            try:
                document = json.loads(self._storage.retrieve_by_key(bucket, key))
            except (ValueError, FileNotFoundError) as error:
                logger.warning("Skipped unreadable document %s/%s: %s", bucket, key, error)
                return None
            if isinstance(document, dict):
                return document
            logger.warning("Skipped document %s/%s: not an object", bucket, key)
            return None

        if not keys:
            return []
        with ThreadPoolExecutor(_READERS) as pool:
            return list(pool.map(read, keys))

    def _documents_with_values(self, bucket: str, objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Return the documents in the order given. Each is read once, as long as it does not change."""
        places = [(bucket, obj["key"], obj.get("etag") or "") for obj in objects]
        known = {place: found for place in places if (found := self._values_cache.get(place)) is not None}
        missing = [place for place in places if place not in known]
        for place, document in zip(missing, self._read(bucket, [key for _, key, _ in missing]), strict=True):
            if document is None:
                continue
            known[place] = {name: document[name] for name in _VALUES_KEPT if name in document}
            if place[2]:  # Without a version nobody could tell that it was replaced.
                self._remember_values(place, known[place])
        return [known[place] for place in places if place in known]

    def _remember_values(self, place: tuple[str, str, str], document: dict[str, Any]) -> None:
        count = 1 + len(document.get("values") or [])
        if self._values_cached + count > _CACHED_VALUES:
            self._values_cache.clear()
            self._values_cached = 0
        self._values_cache[place] = document
        self._values_cached += count

    def has_older_results(self) -> bool:
        """Tell whether there are results that are not shown before `migrate-storage` has run."""
        return has_older_results(self._storage)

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
        prefix = Metric(processor_name, processor_version, metric_name).prefix
        for label in ("metric-values", "aggregates"):
            bucket = self._storage.buckets[label]
            objects, self._complete[label] = self._newest_objects(
                bucket,
                prefix,
                time_range_minutes,
                MINIO_MAX_OBJECTS,
            )
            known = [(obj, facts_in(obj["metadata"])) for obj in objects]
            wanted = [obj for obj, facts in known if facts is None or _is_recent(facts, time_range_minutes)]
            found = self._documents_with_values(bucket, wanted)
            documents = [document for document in found if _is_recent(document, time_range_minutes)]
            values = [value for document in documents for value in document.get("values", [])]
            if values:
                return {
                    "values": values,
                    "aggregation_mask": next(
                        (m for document in documents if (m := document.get("aggregation_mask"))), 0
                    ),
                    "meta": next((meta for document in documents if (meta := document.get("meta"))), None),
                }
        return {"values": [], "aggregation_mask": 0, "meta": None}

    def windows_by_folder(self, metric: MetricInfo, time_range_minutes: int | None) -> list[dict[str, Any]]:
        """Return the windows of a metric in time order: when each began and ended, and its sums for every folder.

        A window from before folders were recorded has no ``folders``.
        """
        bucket = self._storage.buckets["aggregates"]
        prefix = Metric(metric.processor_name, metric.processor_version, metric.metric_name).prefix
        objects, self._complete["aggregates"] = self._newest_objects(
            bucket, prefix, time_range_minutes, MINIO_MAX_OBJECTS
        )
        found = self._documents_with_values(bucket, objects)
        return [document for document in found if _is_recent(document, time_range_minutes)]

    def new_windows(
        self, metric: MetricInfo, minutes: int, known: Container[str], most: int
    ) -> tuple[list[tuple[str, dict[str, Any]]], bool]:
        """Read the windows of a metric that are not known yet, the newest ones first when there are more than ``most``.

        Returns them with their keys, and whether that was all of them.
        """
        bucket = self._storage.buckets["aggregates"]
        prefix = Metric(metric.processor_name, metric.processor_version, metric.metric_name).prefix
        objects, is_all = self._newest_objects(bucket, prefix, minutes, MINIO_MAX_OBJECTS)
        missing = [obj["key"] for obj in objects if obj["key"] not in known]
        wanted = missing[-most:]
        found = zip(wanted, self._read(bucket, wanted), strict=True)
        # One that cannot be read is not asked for again and again.
        return [(key, document or {}) for key, document in found], is_all and len(wanted) == len(missing)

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

        MinIO lists the metadata too. For another storage each object costs one more request. An object never changes
        under its key, so that request is made once per object. The answer is used again for a few seconds.
        """
        bucket = "artifacts"
        with self._artifact_lock:  # Requests that arrive together must not all read everything.
            if not 0 <= time_module.time() - self._artifacts_listed_at < _ARTIFACTS_SECONDS:
                name = self._storage.buckets[bucket]
                objects = list(self._storage.iter_objects(name, limit=MINIO_MAX_OBJECTS, with_metadata=True))
                known = self._artifact_cache
                new = [obj for obj in objects if not known.get(obj["key"])]
                with ThreadPoolExecutor(_READERS) as pool:
                    described = dict(
                        zip(
                            (obj["key"] for obj in new),
                            pool.map(lambda obj: self._describe_artifact(bucket, obj), new),
                            strict=True,
                        )
                    )
                self._artifact_cache = {obj["key"]: known.get(obj["key"]) or described[obj["key"]] for obj in objects}
                self._complete["artifacts"] = len(objects) < MINIO_MAX_OBJECTS
                self._artifacts_listed_at = time_module.time()
            return [artifact for artifact in self._artifact_cache.values() if artifact.get("task_id")]

    def is_complete(self, bucket: str) -> bool:
        """False when the last reading of a bucket stopped at the limit, so that something is missing."""
        return self._complete.get(bucket, True)

    def _describe_artifact(self, bucket: str, listed: dict[str, Any]) -> dict[str, Any]:
        key, metadata = listed["key"], listed["metadata"]
        mime, size, changed = metadata.get("content-type"), listed["size"], listed["last_modified"]
        if mime is None:  # The storage does not list metadata
            try:
                stat = self._storage._client.stat_object(self._storage.buckets[bucket], key)
            except S3Error as error:
                if error.code != "NoSuchKey":  # Deleted since the listing. Anything else is a real failure.
                    raise
                return {}
            metadata, mime, size, changed = stat.metadata or {}, stat.content_type, stat.size, stat.last_modified
        name = metadata.get("x-amz-meta-name", key.split("/")[-1])
        return {
            "task_id": metadata.get("x-amz-meta-task_id", ""),
            "name": name,
            "key": key,
            "bucket": bucket,
            "processor_name": metadata.get("x-amz-meta-processor_name", ""),
            "processor_version": metadata.get("x-amz-meta-processor_version", ""),
            "mime": mime or self._guess_mime_type(name),
            "size": size,
            "last_modified": changed.isoformat() if changed else None,
        }

    def _guess_mime_type(self, filename: str) -> str:
        """Guess MIME type from filename extension.

        Args:
            filename: Artifact filename

        Returns:
            MIME type string

        """
        return get_mime_from_extension(filename)


def _cutoff(minutes: int) -> float:
    return time_module.time() - minutes * 60


def _is_recent(document: dict[str, Any], minutes: int | None) -> bool:
    """Tell whether a window ended within the last minutes. One that does not say when counts as recent."""
    end = document.get("window_end_unix")
    return minutes is None or end is None or end >= _cutoff(minutes)


def _summarize(documents: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Add up documents, given as facts in time order. Return the total and one entry per window.

    A window can have several documents: some measurements arrive late, or the process was restarted.

    ``count`` covers all values, the statistics only the numbers among them. The writer puts 0 into the sum of a
    document without numbers, so ``numeric_count`` decides whether there is a sum at all.
    """
    count = 0
    windows: dict[Any, dict[str, Any]] = {}
    for facts in documents:
        summary = facts["summary"]
        count += summary.get("count") or 0
        start = facts["window_start_unix"]
        window = windows.setdefault(
            start,
            {"start": start, "end": facts["window_end_unix"], "sum": None, "numbers": 0, "min": None, "max": None},
        )
        numbers = summary.get("numeric_count", summary.get("count")) or 0
        if numbers:
            _add(window, {**summary, "numbers": numbers})

    total: dict[str, Any] = {"sum": None, "numbers": 0, "min": None, "max": None}
    for window in windows.values():
        _add(total, window)
    numbers = total.pop("numbers")
    mean = None if total["sum"] is None else total["sum"] / numbers
    return {"count": count, "numeric_count": numbers, "avg": mean, **total}, list(windows.values())


def _add(total: dict[str, Any], part: dict[str, Any]) -> None:
    """Add the sum, the number of numbers, the minimum and the maximum of a part to a total."""
    total["numbers"] += part["numbers"]
    for key, choose in (("sum", sum), ("min", min), ("max", max)):
        known = [value for value in (total[key], part.get(key)) if value is not None]
        total[key] = choose(known) if known else None
