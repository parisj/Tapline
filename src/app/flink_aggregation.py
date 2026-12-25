"""Python-based metric aggregation (default aggregation method).

This job runs separately from the main streaming pipeline.
It consumes METRIC_EMITTED events from Kafka, aggregates them
in time windows, and stores results directly to MinIO.

Key features:
- Preserves raw values (numeric, boolean, 2D points) in aggregates
- Stores aggregation_mask for AggregationType-aware processing
- Supports all value types for COUNTER, RATE, ELLIPSE_2D, CONTOUR_2D, etc.
- Writes directly to MinIO aggregates bucket
- Puts a measurement into the window of its own time (see `event_windows`)

Note: This is the default aggregation method. For Flink SQL aggregation,
set TAPLINE_USE_FLINK_SQL=true environment variable.

Usage:
    pixi run run-flink-agg
    # or
    python -m src.app.flink_aggregation
"""

from __future__ import annotations

import atexit
import json
import threading
import time
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import numpy as np
from confluent_kafka import KafkaException
from dotenv import load_dotenv

from src.app.event_windows import EventWindows, utc_now
from src.app.finite import is_finite, non_finite_to_none
from src.app.signals import install_signal_handlers
from src.app.stored_offsets import document_identity
from src.app.unstored_windows import store_groups
from src.domain.events import EventEnvelope, EventType
from src.flink.config import FlinkConfig, load_flink_config
from src.observability.config import load_observability_config
from src.observability.metrics import (
    FLINK_AGGREGATIONS_PRODUCED,
    configure_metrics,
)
from src.observability.tracing import configure_tracing, shutdown_tracing
from src.storage.config import MinioConfig, load_minio_config
from src.storage.metric_documents import Metric, by_station, store_document
from src.storage.minio_service import MinioStorageService
from src.streaming.config import KafkaConfig, load_kafka_config
from src.streaming.consumer import EventConsumer, MessagePosition
from src.streaming.producer import EventProducer
from src.utils.logging import configure_logging, get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime

    from src.app.stored_offsets import Partition, Progress

logger = get_logger("pipeline.app.flink_aggregation")

# Constants
_LOG_INTERVAL_SEC = 30.0


@dataclass
class MetricAggregate:
    """Accumulated metrics for a single key within a window.

    Handles both numeric values (for SUMMARY, DISTRIBUTION_1D, etc.) and
    structured values like {x, y} dicts (for ELLIPSE_2D, CONTOUR_2D).
    """

    processor_name: str
    processor_version: str
    metric_name: str
    aggregation_mask: int
    meta: dict[str, Any] | None = None
    values: list[Any] = field(default_factory=list)  # Can be float, bool, dict, etc. All numbers are finite.
    stations: list[str | None] = field(default_factory=list)  # where each value came from, None before 0.2.0
    first_event_id: str | None = None
    non_finite_count: int = 0  # Measurements left out because they hold NaN, infinity or a number beyond float
    offsets: dict[Partition, list[int]] = field(default_factory=dict)  # Where all these measurements are in Kafka

    @property
    def count(self) -> int:
        return len(self.values)

    @property
    def numeric_values(self) -> list[float]:
        """Extract only numeric values for statistical calculations."""
        return [float(v) for v in self.values if isinstance(v, (int, float))]

    @property
    def point_values(self) -> list[dict[str, float]]:
        """Extract 2D point values ({x, y} dicts) for ELLIPSE_2D/CONTOUR_2D."""
        return [
            {"x": float(v["x"]), "y": float(v["y"])}
            for v in self.values
            if isinstance(v, dict) and all(isinstance(v.get(axis), (int, float)) for axis in ("x", "y"))
        ]

    @property
    def has_2d_data(self) -> bool:
        """Check if this aggregate contains 2D point data."""
        return len(self.point_values) > 0

    def to_summary(self) -> dict[str, Any]:
        """Generate summary statistics.

        `count` covers the values in the document, `non_finite_count` those left out.
        Includes numeric stats and 2D point stats when applicable.
        """
        nums = self.numeric_values
        points = self.point_values

        summary: dict[str, Any] = {
            "count": self.count,
            "numeric_count": len(nums),
            "non_finite_count": self.non_finite_count,
            **summarize(nums),
        }

        # Add 2D point summary if we have point data
        if points:
            summary["point_count"] = len(points)
            for axis in ("x", "y"):
                axis_summary = summarize([point[axis] for point in points])
                for statistic in ("mean", "min", "max"):
                    summary[f"{axis}_{statistic}"] = axis_summary[statistic]

        return summary


def summarize(values: Sequence[float]) -> dict[str, float | None]:
    """Compute the statistics of finite numbers.

    Matches NumPy's `percentile` and `std(ddof=1)`. A single value has no spread, so its standard deviation is 0. A
    result beyond the float range is None: unknown, and valid JSON.
    """
    if not values:
        return {
            "sum": 0.0,
            "mean": 0.0,
            "std": 0.0,
            "min": None,
            "max": None,
            "median": None,
            "p95": None,
            "p99": None,
        }

    data = np.asarray(values, dtype=np.float64)
    with np.errstate(over="ignore", invalid="ignore"):
        median, p95, p99 = np.percentile(data, [50, 95, 99])
        statistics = {
            "sum": data.sum(),
            "mean": data.mean(),
            "std": data.std(ddof=1) if len(data) > 1 else 0.0,
            "min": data.min(),
            "max": data.max(),
            "median": median,
            "p95": p95,
            "p99": p99,
        }
    return {name: float(value) if np.isfinite(value) else None for name, value in statistics.items()}


@dataclass
class AggregationWindow:
    """A window with the aggregates that are not stored yet."""

    start: datetime
    end: datetime
    aggregates: dict[Metric, MetricAggregate] = field(default_factory=dict)


class TumblingWindowAggregator:
    """Simple tumbling window aggregator for metrics.

    A window that could not be stored is kept and tried again by the next flush. Each flush returns how far the
    partitions are stored now, which may be committed.
    """

    def __init__(
        self,
        window_size_sec: int,
        storage: MinioStorageService,
        producer: EventProducer,
        clock: Callable[[], datetime] = utc_now,
        allowed_lateness_sec: float = 0,
    ) -> None:
        self._window_size_sec = window_size_sec
        self._storage = storage
        self._producer = producer
        self._windows = EventWindows(
            window_size_sec,
            allowed_lateness_sec,
            AggregationWindow,
            self._store_window,
            clock,
        )
        self._lock = threading.Lock()
        self._aggregates_produced = 0

    def add_metric(
        self,
        event_payload: dict[str, Any],
        event_id: str | None = None,
        timestamp: object = None,
        position: MessagePosition | None = None,
    ) -> None:
        """Add a metric event to the window of its time.

        Handles all value types:
        - Numeric (int, float): For SUMMARY, DISTRIBUTION_1D, COUNTER, RATE
        - Boolean: For COUNTER (converted to 0/1)
        - Dict with x,y: For ELLIPSE_2D, CONTOUR_2D (2D point data)
        """
        try:
            value = event_payload.get("value")
            description = non_finite_to_none({k: v for k, v in event_payload.items() if k != "value"})

            # Skip None values
            if value is None:
                return

            key = Metric.of(description)

            with self._lock:
                aggregates = self._windows.window_at(self._windows.time_of(timestamp)).aggregates

                # Add to accumulator
                if key not in aggregates:
                    aggregates[key] = MetricAggregate(
                        processor_name=key.processor,
                        processor_version=key.version,
                        metric_name=key.name,
                        aggregation_mask=description.get("aggregation_mask", 0),
                        meta=description.get("meta"),
                        first_event_id=event_id,
                    )
                aggregate = aggregates[key]

                # Store value as appropriate type
                if is_finite(value):
                    station = description.get("directory_key")
                    aggregate.stations.append(None if station is None else str(station))
                if not is_finite(value):
                    aggregate.non_finite_count += 1
                elif isinstance(value, bool):
                    # Convert boolean to int for counting
                    aggregate.values.append(1 if value else 0)
                elif isinstance(value, (int, float)):
                    aggregate.values.append(float(value))
                else:
                    # Preserve other values as they are (e.g., {x, y} for 2D points)
                    aggregate.values.append(value)

                if position is not None:
                    aggregate.offsets.setdefault((position.topic, position.partition), []).append(position.offset)
                    self._windows.hold(position)

        except Exception as e:
            # A malformed payload stays malformed; it must not stop the measurements after it.
            logger.warning("Failed to add metric: %s", e)

    def time_of(self, stamp: object) -> datetime:
        """Return when a measurement was taken, see `EventWindows.time_of`."""
        return self._windows.time_of(stamp)

    def is_new(self, position: MessagePosition, committed_note: Callable[[str, int], str]) -> bool:
        """Remember that a message was read; return False when an earlier run has stored it."""
        with self._lock:
            return self._windows.is_new(position, committed_note)

    def flush_ended(self) -> list[Progress]:
        """Store every window whose time is over, including those that failed before."""
        with self._lock:
            self._windows.store_due()
            return self._progress()

    def flush(self) -> list[Progress]:
        """Force flush all windows, also the running ones (for graceful shutdown)."""
        with self._lock:
            self._windows.store_all()
            return self._progress()

    def _progress(self) -> list[Progress]:
        progress = self._windows.progress()
        self._windows.confirm(progress)  # The consumer keeps it until Kafka has it
        return progress

    def discard(self) -> None:
        """Forget what is not stored. Kafka delivers it again, from the committed offsets on."""
        with self._lock:
            self._windows.clear()

    def _store_window(self, window: AggregationWindow, deadline: float) -> bool:
        """Store what is left of a window; return True when it is complete."""
        stored = store_groups(window.aggregates, lambda _key, group: self._store_aggregate(window, group), deadline)
        logger.info("Flushed window %s: %d aggregates", window.start.isoformat(), stored)
        return not window.aggregates

    def _store_aggregate(self, window: AggregationWindow, aggregate: MetricAggregate) -> None:
        """Write one aggregate to storage and announce it in Kafka."""
        if aggregate.count == 0 and aggregate.non_finite_count == 0:
            return

        summary = aggregate.to_summary()
        aggregate_doc = {
            "processor_name": aggregate.processor_name,
            "processor_version": aggregate.processor_version,
            "metric_name": aggregate.metric_name,
            "aggregation_mask": aggregate.aggregation_mask,
            "meta": aggregate.meta,
            "window_start": window.start.isoformat(),
            "window_end": window.end.isoformat(),
            "window_start_unix": int(window.start.timestamp()),
            "window_end_unix": int(window.end.timestamp()),
            "window_size_sec": self._window_size_sec,
            "first_event_id": aggregate.first_event_id,
            "summary": summary,
            "values": aggregate.values,  # Include raw values for detailed analysis
            "stations": by_station(aggregate.values, aggregate.stations),
        }
        metric = Metric(aggregate.processor_name, aggregate.processor_version, aggregate.metric_name)
        identity = document_identity(aggregate.offsets, aggregate.first_event_id)
        path = store_document(self._storage, "aggregates", metric, aggregate_doc, identity)
        self._windows.release(aggregate.offsets)
        logger.info(
            "Stored aggregate: %s/%s/%s, count=%d, path=%s",
            aggregate.processor_name,
            aggregate.processor_version,
            aggregate.metric_name,
            aggregate.count,
            path,
        )
        self._aggregates_produced += 1
        FLINK_AGGREGATIONS_PRODUCED.inc()

        try:
            self._producer.publish_aggregate_produced(
                source_id="flink_aggregation",
                processor_name=aggregate.processor_name,
                processor_version=aggregate.processor_version,
                metric_name=aggregate.metric_name,
                window_start=window.start.isoformat(),
                window_end=window.end.isoformat(),
                count=aggregate.count,
                summary=summary,
                object_ref=path,
            )
        except Exception:
            # The stored document is the result; the event only announces it. Repeating the window for a missing
            # announcement would hold back measurements that are already safe.
            logger.exception("Failed to announce aggregate %s", path)

    @property
    def is_empty(self) -> bool:
        """True when no measurement waits to be stored."""
        return self._windows.is_empty

    @property
    def is_full(self) -> bool:
        """True when storage fails and no more measurements may be taken in."""
        return self._windows.is_full

    @property
    def aggregates_produced(self) -> int:
        return self._aggregates_produced


class MetricConsumer(Protocol):
    """What the aggregation needs from a Kafka consumer (see `EventConsumer`)."""

    def poll(self, timeout: float = 1.0) -> EventEnvelope | None:
        """Return the next event, or None when there is none within the timeout."""
        ...

    @property
    def position(self) -> MessagePosition | None:
        """Position of the most recently returned event."""
        ...

    def committed_note(self, topic: str, partition: int) -> str:
        """Return the note at the committed offset of a partition."""
        ...

    def mark_processed(self, position: MessagePosition | None = None, note: str = "") -> None:
        """Mark this message and all earlier ones in its partition as processed, with a note for the next reader."""
        ...

    def commit_processed(self) -> None:
        """Commit the offsets of all marked messages; raise KafkaException if the broker refuses."""
        ...

    def get_assignment(self) -> list[tuple[str, int]]:
        """Return the assigned (topic, partition) pairs."""
        ...

    def pause_partition(self, topic: str, partition: int) -> None:
        """Deliver no messages of this partition until resumed."""
        ...

    def resume_all(self) -> None:
        """Resume all paused partitions."""
        ...

    def close(self) -> None:
        """Commit the marked messages and leave the consumer group."""
        ...


def aggregate_metrics(
    consumer: MetricConsumer,
    aggregator: TumblingWindowAggregator,
    stop_event: threading.Event,
) -> int:
    """Feed metric events into windows until stopped, and commit what is stored.

    A message is marked as processed once it and all earlier ones are stored, so the consumer can commit its marks at
    any time: here, when it closes and when partitions move. The note says which later ones are stored too.

    Returns:
        Number of metric events processed

    """
    events_processed = 0
    last_log_time = time.time()
    commit_due = False
    paused = False
    event: EventEnvelope | None = None

    try:
        while not stop_event.is_set():
            # Polling goes on while paused, otherwise Kafka hands the partitions to somebody else.
            if aggregator.is_full:
                # An event despite the pause comes from a partition assigned since; pause that one too.
                if not paused or event is not None:
                    logger.warning("Storage fails and the buffer is full: not reading more metrics")
                    for topic, partition in consumer.get_assignment():
                        consumer.pause_partition(topic, partition)
                    paused = True
            elif paused:
                consumer.resume_all()
                paused = False

            event = consumer.poll(timeout=1.0)

            commit_due |= _mark(consumer, aggregator.flush_ended())
            if commit_due:
                commit_due = not _commit(consumer)

            if event is not None:
                position = consumer.position
                is_new = position is None or aggregator.is_new(position, consumer.committed_note)
                if is_new and event.event_type == EventType.METRIC_EMITTED:
                    aggregator.add_metric(event.payload, event.event_id, event.timestamp, position)
                    events_processed += 1

            # Periodic logging
            now = time.time()
            if now - last_log_time >= _LOG_INTERVAL_SEC:
                logger.info(
                    "Aggregation status: events_processed=%d, aggregates_produced=%d",
                    events_processed,
                    aggregator.aggregates_produced,
                )
                last_log_time = now

    finally:
        _mark(consumer, aggregator.flush())
        if not aggregator.is_empty:
            logger.error("Stopped before all windows were stored; their metrics are read again after the next start")
        consumer.close()

    return events_processed


def _mark(consumer: MetricConsumer, stored: list[Progress]) -> bool:
    """Mark stored messages as processed; return whether there were any."""
    for (topic, partition), offset, note in stored:
        consumer.mark_processed(MessagePosition(topic, partition, offset - 1), note)
    return bool(stored)


def _decode_metric(time_of: Callable[[object], datetime], text: str) -> EventEnvelope:
    """Read an event of which only the type and the payload have to be right.

    The collector takes the same ones. If the two differed, a value would be in one bucket and not in the other.
    """
    event = json.loads(text)
    time = time_of(event.get("timestamp"))
    return EventEnvelope.from_dict(
        {"event_id": None, "source_id": "", "content_hash": "", **event, "timestamp": time.isoformat()},
    )


def _store_and_discard(aggregator: TumblingWindowAggregator, consumer: MetricConsumer) -> None:
    """Hand everything over before the partitions move: what is stored gets committed, the rest is read again."""
    _mark(consumer, aggregator.flush())
    if not aggregator.is_empty:
        logger.error("Partitions move before all windows are stored; the next owner reads their metrics again")
    aggregator.discard()


def _commit(consumer: MetricConsumer) -> bool:
    try:
        consumer.commit_processed()
    except KafkaException as e:
        # The marks remain, so a later commit covers them.
        logger.warning("Failed to commit offsets: %s", e)
        return False
    return True


def run_aggregation_job(
    flink_config: FlinkConfig,
    kafka_config: KafkaConfig,
    minio_config: MinioConfig,
    stop_event: threading.Event,
    clock: Callable[[], datetime] = utc_now,
) -> None:
    """Run the metric aggregation job."""
    # Initialize storage and producer
    storage = MinioStorageService(minio_config)
    producer = EventProducer(kafka_config)

    # Create aggregator
    aggregator = TumblingWindowAggregator(
        window_size_sec=flink_config.tumbling_size_sec,
        storage=storage,
        producer=producer,
        clock=clock,
        allowed_lateness_sec=flink_config.allowed_lateness_sec,
    )

    # Create consumer for metrics topic. A window mixes all partitions, so it can only be handed over as a whole. These
    # strategies take away all partitions in a rebalance; the cooperative one would keep some, and their measurements
    # would be lost with a window that is discarded.
    consumer = EventConsumer(
        config=replace(kafka_config, consumer_partition_assignment_strategy="range,roundrobin"),
        topics=[kafka_config.topic_metrics],
        group_id=flink_config.kafka_consumer_group,
        before_revoke=partial(_store_and_discard, aggregator),
        on_lost=aggregator.discard,
        decode=partial(_decode_metric, aggregator.time_of),
    )

    logger.info(
        "Aggregation job started: window_size=%ds, allowed_lateness=%ds, topic=%s, group=%s",
        flink_config.tumbling_size_sec,
        flink_config.allowed_lateness_sec,
        kafka_config.topic_metrics,
        flink_config.kafka_consumer_group,
    )

    try:
        events_processed = aggregate_metrics(consumer, aggregator, stop_event)
        logger.info(
            "Aggregation job stopped: events_processed=%d, aggregates_produced=%d",
            events_processed,
            aggregator.aggregates_produced,
        )
    finally:
        producer.close()


def main() -> None:
    """Main entry point for Flink aggregation job."""
    load_dotenv()

    # Load configs
    obs_config = load_observability_config(Path("src/config/observability.toml"))
    flink_config = load_flink_config(Path("src/config/flink.toml"))
    kafka_config = load_kafka_config(Path("src/config/kafka.toml"))
    minio_config = load_minio_config(Path("src/config/minio.toml"))

    # Configure logging and observability
    configure_logging(obs_config)
    configure_tracing(obs_config)
    atexit.register(shutdown_tracing)

    # Start metrics server on different port to avoid conflict
    obs_config_metrics = obs_config
    metrics_port = 8001
    if obs_config.metrics_enabled:
        # Use port 8001 for aggregation job
        obs_config_metrics = replace(obs_config, metrics_port=metrics_port)
        configure_metrics(obs_config_metrics)
        logger.info("Metrics server started on port %d", obs_config_metrics.metrics_port)

    logger.info("Starting Flink aggregation job...")

    stop_event = threading.Event()
    install_signal_handlers(stop_event)

    # Run aggregation
    run_aggregation_job(flink_config, kafka_config, minio_config, stop_event)

    logger.info("Flink aggregation job stopped.")


if __name__ == "__main__":
    main()
