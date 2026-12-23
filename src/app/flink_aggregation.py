"""Python-based metric aggregation (default aggregation method).

This job runs separately from the main streaming pipeline.
It consumes METRIC_EMITTED events from Kafka, aggregates them
in time windows, and stores results directly to MinIO.

Key features:
- Preserves raw values (numeric, boolean, 2D points) in aggregates
- Stores aggregation_mask for AggregationType-aware processing
- Supports all value types for COUNTER, RATE, ELLIPSE_2D, CONTOUR_2D, etc.
- Writes directly to MinIO aggregates bucket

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
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import numpy as np
from confluent_kafka import KafkaException
from dotenv import load_dotenv

from src.app.finite import is_finite, non_finite_to_none
from src.app.signals import install_signal_handlers
from src.app.unstored_windows import UnstoredWindows, store_groups
from src.domain.events import EventType
from src.flink.config import FlinkConfig, load_flink_config
from src.observability.config import load_observability_config
from src.observability.metrics import (
    FLINK_AGGREGATIONS_PRODUCED,
    configure_metrics,
)
from src.observability.tracing import configure_tracing, shutdown_tracing
from src.storage.config import MinioConfig, load_minio_config
from src.storage.minio_service import MinioStorageService
from src.streaming.config import KafkaConfig, load_kafka_config
from src.streaming.consumer import EventConsumer
from src.streaming.producer import EventProducer
from src.utils.logging import configure_logging, get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from src.domain.events import EventEnvelope
    from src.streaming.consumer import MessagePosition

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
    # First measurement of this aggregate. It keeps two documents apart that are otherwise equal, for example the two
    # halves of a minute with a restart in between: storage keeps equal content only once.
    first_event_id: str | None = None
    non_finite_count: int = 0  # Measurements left out because they hold NaN, infinity or a number beyond float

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
class ClosedWindow:
    """A window that takes no more measurements, with the aggregates that are not stored yet."""

    start: datetime
    end: datetime
    aggregates: dict[tuple[str, str, str], MetricAggregate]
    # Last message per (topic, partition) that this window or an earlier one contains
    last_positions: dict[tuple[str, int], MessagePosition] = field(default_factory=dict)

    @property
    def measurement_count(self) -> int:
        return sum(aggregate.count for aggregate in self.aggregates.values())


def _utc_now() -> datetime:
    return datetime.now(UTC)


class TumblingWindowAggregator:
    """Simple tumbling window aggregator for metrics.

    This is a lightweight Python implementation of what PyFlink would do.
    For production, consider using actual PyFlink with windowed operations.

    A window that could not be stored is kept and tried again by the next flush. Each flush returns the Kafka positions
    that are stored now and may be committed.
    """

    def __init__(
        self,
        window_size_sec: int,
        storage: MinioStorageService,
        producer: EventProducer,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._window_size_sec = window_size_sec
        self._storage = storage
        self._producer = producer
        self._clock = clock

        # Current window state keyed by (processor_name, processor_version, metric_name)
        self._current_window: dict[tuple[str, str, str], MetricAggregate] = {}
        self._window_start: datetime | None = None
        self._window_end: datetime | None = None
        self._last_positions: dict[tuple[str, int], MessagePosition] = {}
        self._unstored = UnstoredWindows(self._store_window)

        self._lock = threading.Lock()
        self._aggregates_produced = 0

    def add_metric(self, event_payload: dict[str, Any], event_id: str | None = None) -> None:
        """Add a metric event to the current window.

        Handles all value types:
        - Numeric (int, float): For SUMMARY, DISTRIBUTION_1D, COUNTER, RATE
        - Boolean: For COUNTER (converted to 0/1)
        - Dict with x,y: For ELLIPSE_2D, CONTOUR_2D (2D point data)
        """
        try:
            value = event_payload.get("value")
            description = non_finite_to_none({k: v for k, v in event_payload.items() if k != "value"})
            processor_name = description.get("processor_name", "unknown")
            processor_version = description.get("processor_version", "0.0.0")
            metric_name = description.get("metric_name", "unknown")
            aggregation_mask = description.get("aggregation_mask", 0)
            meta = description.get("meta")

            # Skip None values
            if value is None:
                return

            key = (processor_name, processor_version, metric_name)

            with self._lock:
                now = self._clock()
                self._close_window_if_ended(now)
                if self._window_start is None:
                    self._init_window(now)

                # Add to accumulator
                if key not in self._current_window:
                    self._current_window[key] = MetricAggregate(
                        processor_name=processor_name,
                        processor_version=processor_version,
                        metric_name=metric_name,
                        aggregation_mask=aggregation_mask,
                        meta=meta,
                        first_event_id=event_id,
                    )

                # Store value as appropriate type
                if not is_finite(value):
                    self._current_window[key].non_finite_count += 1
                elif isinstance(value, bool):
                    # Convert boolean to int for counting
                    self._current_window[key].values.append(1 if value else 0)
                elif isinstance(value, (int, float)):
                    self._current_window[key].values.append(float(value))
                else:
                    # Preserve other values as they are (e.g., {x, y} for 2D points)
                    self._current_window[key].values.append(value)

        except Exception as e:
            # A malformed payload stays malformed; it must not stop the measurements after it.
            logger.warning("Failed to add metric: %s", e)

    def note_read(self, position: MessagePosition) -> None:
        """Remember that everything up to this message has been added."""
        with self._lock:
            self._last_positions[position.topic, position.partition] = position

    def _init_window(self, now: datetime) -> None:
        """Initialize a new window starting at the given time."""
        # Align to window boundary
        epoch_sec = int(now.timestamp())
        window_start_sec = (epoch_sec // self._window_size_sec) * self._window_size_sec

        self._window_start = datetime.fromtimestamp(window_start_sec, tz=UTC)
        self._window_end = datetime.fromtimestamp(
            window_start_sec + self._window_size_sec,
            tz=UTC,
        )
        self._current_window = {}

        logger.debug(
            "New window: %s to %s",
            self._window_start.isoformat(),
            self._window_end.isoformat(),
        )

    def _close_window(self) -> None:
        """Hand the current window over for storing."""
        if self._window_start is not None and self._window_end is not None and self._current_window:
            self._unstored.append(
                ClosedWindow(self._window_start, self._window_end, self._current_window, self._last_positions),
            )
            self._last_positions = {}
        self._current_window = {}
        self._window_start = None
        self._window_end = None

    def _close_window_if_ended(self, now: datetime) -> None:
        if self._window_end is not None and now >= self._window_end:
            self._close_window()

    def flush_ended(self) -> list[MessagePosition]:
        """Store every window whose time is over, including those that failed before."""
        with self._lock:
            self._close_window_if_ended(self._clock())
            return self._store_waiting(force=False)

    def flush(self) -> list[MessagePosition]:
        """Force flush all windows, also the running one (for graceful shutdown)."""
        with self._lock:
            self._close_window()
            return self._store_waiting(force=True)

    def _store_waiting(self, *, force: bool) -> list[MessagePosition]:
        stored = self._unstored.store_waiting(force=force)
        return [position for window in stored for position in window.last_positions.values()]

    def discard(self) -> None:
        """Forget what is not stored. Kafka delivers it again, from the committed offsets on."""
        with self._lock:
            self._current_window = {}
            self._window_start = None
            self._window_end = None
            self._last_positions = {}
            self._unstored.clear()

    def _store_window(self, window: ClosedWindow, deadline: float) -> bool:
        """Store what is left of a window; return True when it is complete."""
        stored = store_groups(window.aggregates, lambda _key, group: self._store_aggregate(window, group), deadline)
        logger.info("Flushed window %s: %d aggregates", window.start.isoformat(), stored)
        return not window.aggregates

    def _store_aggregate(self, window: ClosedWindow, aggregate: MetricAggregate) -> None:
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
        }
        object_ref = self._storage.store(
            data=json.dumps(aggregate_doc, indent=2, allow_nan=False).encode("utf-8"),
            bucket=self._storage.buckets["aggregates"],
            mime="application/json",
        )
        logger.info(
            "Stored aggregate: %s/%s/%s, count=%d, path=%s",
            aggregate.processor_name,
            aggregate.processor_version,
            aggregate.metric_name,
            aggregate.count,
            object_ref.full_path,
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
                object_ref=object_ref.full_path,
            )
        except Exception:
            # The stored document is the result; the event only announces it. Repeating the window for a missing
            # announcement would hold back measurements that are already safe.
            logger.exception("Failed to announce aggregate %s", object_ref.full_path)

    @property
    def is_empty(self) -> bool:
        """True when no measurement waits to be stored."""
        return not self._current_window and not self._unstored

    @property
    def is_full(self) -> bool:
        """True when storage fails and no more measurements may be taken in."""
        return self._unstored.is_full(sum(aggregate.count for aggregate in self._current_window.values()))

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

    def mark_processed(self, position: MessagePosition | None = None) -> None:
        """Mark this message and all earlier ones in its partition as processed."""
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

    A message is marked as processed once the window that contains it is stored, so the consumer can commit its marks
    at any time: here, when it closes and when partitions move.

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

            # Before the new event is added, because that one belongs to the next window
            commit_due |= _mark(consumer, aggregator.flush_ended())
            if commit_due:
                commit_due = not _commit(consumer)

            if event is not None:
                if event.event_type == EventType.METRIC_EMITTED:
                    aggregator.add_metric(event.payload, event.event_id)
                    events_processed += 1
                if consumer.position is not None:
                    aggregator.note_read(consumer.position)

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


def _mark(consumer: MetricConsumer, stored: list[MessagePosition]) -> bool:
    """Mark stored messages as processed; return whether there were any."""
    for position in stored:
        consumer.mark_processed(position)
    return bool(stored)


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
    )

    logger.info(
        "Aggregation job started: window_size=%ds, topic=%s, group=%s",
        flink_config.tumbling_size_sec,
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
