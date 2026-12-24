"""Metric values collector for raw value storage and analysis.

Stores raw metric values to MinIO for AggregationType-specific computations
(histograms, ellipses, contours, rates, counters). Values are stored in
time-windowed buckets matching Flink aggregation windows.

The offsets of a window are committed after all of it is stored. See `unstored_windows` for what happens while
storage is away.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from confluent_kafka import Consumer, KafkaError, KafkaException, TopicPartition

from src.app.finite import is_finite, non_finite_to_none
from src.app.unstored_windows import UnstoredWindows, store_groups
from src.streaming.config import build_security_config
from src.streaming.consumer import check_coordinator
from src.utils.logging import get_logger

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable

    from confluent_kafka import Message

    from src.flink.config import FlinkConfig
    from src.storage.minio_service import MinioStorageService
    from src.streaming.config import KafkaConfig

logger = get_logger("pipeline.app.metric_values_collector")

# Constants
_LOG_INTERVAL_SEC = 30.0
_TOPIC_RETRY_INTERVAL_SEC = 5.0

MetricKey = tuple[str, str, str]  # processor_name, processor_version, metric_name


@dataclass(frozen=True)
class _FirstMeasurement:
    """What the first measurement of a metric says about all of them in the window."""

    aggregation_mask: int
    meta: dict[str, Any] | None
    source: str


class MetricValuesWindow:
    """Collects metric values within a time window."""

    def __init__(self, window_start: datetime, window_end: datetime) -> None:
        self.window_start = window_start
        self.window_end = window_end
        self.metrics: dict[MetricKey, list[dict[str, Any]]] = defaultdict(list)
        self.first: dict[MetricKey, _FirstMeasurement] = {}
        self.non_finite_counts: dict[MetricKey, int] = defaultdict(int)
        # Next offset to read per (topic, partition) once this window is stored
        self.next_offsets: dict[tuple[str, int], int] = {}

    def add(
        self,
        processor_name: str,
        processor_version: str,
        metric_name: str,
        value: float | bool | dict | list,
        aggregation_mask: int,
        meta: dict | None,
        source: str = "",
    ) -> None:
        """Add a metric value to the window.

        `source` names the Kafka message, so that the object keys of two parts of one window differ.
        """
        key = (processor_name, processor_version, metric_name)
        entries = self.metrics[key]
        self.first.setdefault(key, _FirstMeasurement(aggregation_mask, meta, source))
        if not is_finite(value):
            self.non_finite_counts[key] += 1
            return
        entries.append(
            {
                "value": value,
                "aggregation_mask": aggregation_mask,
                "meta": meta,
            },
        )

    @property
    def measurement_count(self) -> int:
        """Number of values held."""
        return sum(len(entries) for entries in self.metrics.values())


def _get_window_boundaries(timestamp: datetime, window_size_sec: int) -> tuple[datetime, datetime]:
    """Calculate window boundaries for a given timestamp."""
    epoch_sec = int(timestamp.timestamp())
    window_start_sec = (epoch_sec // window_size_sec) * window_size_sec
    window_start = datetime.fromtimestamp(window_start_sec, tz=UTC)
    window_end = datetime.fromtimestamp(window_start_sec + window_size_sec, tz=UTC)
    return window_start, window_end


def _store_window_values(
    window: MetricValuesWindow,
    storage: MinioStorageService,
    deadline: float = math.inf,
) -> int:
    """Store values from a window to MinIO and remove the stored metrics from it.

    What is left in `window.metrics` failed, or did not fit before the `time.monotonic()` deadline.

    Returns
    -------
        Number of metric groups stored

    """
    for key in [key for key, entries in window.metrics.items() if not entries and not window.non_finite_counts[key]]:
        del window.metrics[key]

    return store_groups(
        window.metrics,
        lambda key, entries: _store_metric_values(window, key, [entry["value"] for entry in entries], storage),
        deadline,
    )


def _store_metric_values(
    window: MetricValuesWindow,
    metric: MetricKey,
    values: list[Any],
    storage: MinioStorageService,
) -> None:
    """Store the values of one metric in one window."""
    processor_name, processor_version, metric_name = metric
    first = window.first[metric]

    doc = {
        "processor_name": processor_name,
        "processor_version": processor_version,
        "metric_name": metric_name,
        "aggregation_mask": first.aggregation_mask,
        "meta": first.meta,
        "window_start": window.window_start.isoformat(),
        "window_end": window.window_end.isoformat(),
        "window_start_unix": int(window.window_start.timestamp()),
        "window_end_unix": int(window.window_end.timestamp()),
        "count": len(values),
        "non_finite_count": window.non_finite_counts[metric],
        "values": values,
    }

    # The key depends only on the input, so a repeated write replaces the object. The first message is part of it:
    # after a restart within the window, the second part must not replace the first.
    identity = json.dumps([*metric, window.window_start.isoformat(), first.source])
    content_hash = hashlib.sha256(identity.encode()).hexdigest()

    storage.store_with_key(
        data=json.dumps(doc, allow_nan=False).encode(),
        bucket=storage.buckets["metric-values"],
        key=f"{content_hash[:2]}/{content_hash[2:4]}/{content_hash}",
        mime="application/json",
    )

    logger.debug(
        "Stored values: %s/%s/%s [%s], count=%d",
        processor_name,
        processor_version,
        metric_name,
        window.window_start.isoformat(),
        len(values),
    )


def _utc_now() -> datetime:
    return datetime.now(UTC)


class _ValuesCollector:
    """Sorts messages into windows, stores ended windows and commits their offsets."""

    def __init__(
        self,
        storage: MinioStorageService,
        window_size_sec: int,
        clock: Callable[[], datetime],
    ) -> None:
        self._storage = storage
        self._window_size_sec = window_size_sec
        self._clock = clock
        self._current: MetricValuesWindow | None = None
        self._unstored = UnstoredWindows(self._store_window)
        self._read_offsets: dict[tuple[str, int], int] = {}  # Messages read since the last window was closed
        self._stored_offsets: dict[tuple[str, int], int] = {}  # Stored and not committed yet
        self.events_processed = 0
        self.values_stored = 0
        self.windows_flushed = 0

    @property
    def is_full(self) -> bool:
        """True when storage fails and no more measurements may be taken in."""
        return self._unstored.is_full(self._current.measurement_count if self._current else 0)

    def add(self, msg: Message) -> None:
        """Take in one message; one that holds no measurement is skipped."""
        topic, partition, offset = msg.topic(), msg.partition(), msg.offset()
        if topic is None or partition is None or offset is None:
            return
        self._read_offsets[topic, partition] = offset + 1
        try:
            self._add_measurement(msg.value(), source=f"{topic}/{partition}/{offset}")
        except Exception as e:
            # A malformed message stays malformed; it must not stop the measurements after it.
            logger.warning(
                "Failed to process message: partition=%s, offset=%s, error=%s",
                partition,
                offset,
                e,
            )

    def _add_measurement(self, message: str | bytes | None, source: str) -> None:
        if message is None:
            return
        # Not orjson: it rejects the NaN that producers write, and the measurement would go uncounted.
        event = json.loads(message)
        if event.get("event_type") != "METRIC_EMITTED":
            return
        payload = event.get("payload", {})
        value = payload.get("value")
        if value is None:
            return

        if self._current is None:
            self._current = MetricValuesWindow(*_get_window_boundaries(self._clock(), self._window_size_sec))
        description = non_finite_to_none({k: v for k, v in payload.items() if k != "value"})
        self._current.add(
            processor_name=description.get("processor_name", "unknown"),
            processor_version=description.get("processor_version", "0.0.0"),
            metric_name=description.get("metric_name", "unknown"),
            value=value,
            aggregation_mask=description.get("aggregation_mask", 0),
            meta=description.get("meta"),
            source=source,
        )
        self.events_processed += 1

    def store_ended(self, consumer: Consumer) -> None:
        """Store every window whose time is over, including those that failed before, and commit."""
        if self._current is not None and self._clock() >= self._current.window_end:
            self._close_current()
        self._store_and_commit(consumer, force=False)

    def store_all(self, consumer: Consumer) -> None:
        """Store all windows, also the running one, and commit."""
        self._close_current()
        self._store_and_commit(consumer, force=True)
        if self._unstored:
            logger.error("Not all windows are stored; their values stay uncommitted and are read again")

    def discard(self) -> None:
        """Forget what is not stored. Kafka delivers it again, from the committed offsets on."""
        self._current = None
        self._unstored.clear()
        self._read_offsets.clear()
        self._stored_offsets.clear()

    def _close_current(self) -> None:
        if self._current is None:
            return
        self._current.next_offsets = self._read_offsets
        self._read_offsets = {}
        self._unstored.append(self._current)
        self._current = None

    def _store_window(self, window: MetricValuesWindow, deadline: float) -> bool:
        self.values_stored += _store_window_values(window, self._storage, deadline)
        return not window.metrics

    def _store_and_commit(self, consumer: Consumer, *, force: bool) -> None:
        for window in self._unstored.store_waiting(force=force):
            self._stored_offsets.update(window.next_offsets)
            self.windows_flushed += 1
        if not self._stored_offsets:
            return

        offsets = [
            TopicPartition(topic, partition, offset) for (topic, partition), offset in self._stored_offsets.items()
        ]
        try:
            check_coordinator(consumer, offsets)
            consumer.commit(offsets=offsets, asynchronous=False)
        except KafkaException as e:
            # The offsets are kept for the next attempt.
            logger.warning("Failed to commit offsets: %s", e)
            return
        self._stored_offsets.clear()


def _create_consumer(kafka_config: KafkaConfig, group_id: str, topic: str, collector: _ValuesCollector) -> Consumer:
    """Create a Kafka consumer for metric events."""
    consumer_config: dict[str, str | int | bool] = {
        "bootstrap.servers": kafka_config.bootstrap_servers,
        "client.id": f"{kafka_config.client_id}-values-collector",
        "group.id": group_id,
        "auto.offset.reset": kafka_config.consumer_auto_offset_reset,
        "enable.auto.commit": False,
        "session.timeout.ms": kafka_config.consumer_session_timeout_ms,
        "heartbeat.interval.ms": kafka_config.consumer_heartbeat_interval_ms,
        "max.poll.interval.ms": kafka_config.consumer_max_poll_interval_ms,
        **build_security_config(kafka_config),
    }

    # A rebalance takes all partitions away (the default assignors do not keep any). Whoever gets them continues at
    # the committed offsets, so what is held here would be stored twice.
    def on_revoke(consumer: Consumer, _partitions: list[TopicPartition]) -> None:
        collector.store_all(consumer)
        collector.discard()

    def on_lost(_consumer: Consumer, _partitions: list[TopicPartition]) -> None:
        collector.discard()

    consumer = Consumer(consumer_config)  # type: ignore[arg-type]
    consumer.subscribe([topic], on_revoke=on_revoke, on_lost=on_lost)
    return consumer


def _poll(consumer: Consumer, topic: str) -> tuple[Message | None, bool]:
    """Poll once.

    Returns:
        The message, if there is a valid one, and whether the topic exists

    """
    try:
        msg = consumer.poll(timeout=1.0)
    except KafkaException as e:
        if "UNKNOWN_TOPIC_OR_PART" not in str(e):
            raise
        return None, False

    err = msg.error() if msg is not None else None
    if err is None:
        return msg, True
    if err.code() == KafkaError.UNKNOWN_TOPIC_OR_PART:  # type: ignore[attr-defined]
        return None, False
    if err.code() != KafkaError._PARTITION_EOF:  # type: ignore[attr-defined]
        logger.error("Consumer error on topic %s: %s", topic, err)
    return None, True


def run_metric_values_collector(
    flink_config: FlinkConfig,
    kafka_config: KafkaConfig,
    storage: MinioStorageService,
    stop_event: threading.Event,
    clock: Callable[[], datetime] = _utc_now,
) -> None:
    """Run the metric values collector.

    Args:
        flink_config: Flink configuration (for window size)
        kafka_config: Kafka configuration
        storage: MinIO storage service
        stop_event: Event to signal shutdown
        clock: Current time

    """
    group_id = f"{flink_config.kafka_consumer_group}-values-collector"
    topic = kafka_config.topic_metrics
    window_size_sec = flink_config.tumbling_size_sec

    collector = _ValuesCollector(storage, window_size_sec, clock)
    consumer = _create_consumer(kafka_config, group_id, topic, collector)

    logger.info(
        "Metric values collector started: topic=%s, group=%s, window_size=%ds",
        topic,
        group_id,
        window_size_sec,
    )

    last_log_time = time.time()
    paused = False
    msg: Message | None = None

    try:
        while not stop_event.is_set():
            # Polling goes on while paused, otherwise Kafka hands the partitions to somebody else.
            if collector.is_full:
                # A message despite the pause comes from a partition assigned since; pause that one too.
                if not paused or msg is not None:
                    logger.warning("Storage fails and the buffer is full: not reading more values")
                    consumer.pause(consumer.assignment())
                    paused = True
            elif paused:
                consumer.resume(consumer.assignment())
                paused = False

            msg, topic_exists = _poll(consumer, topic)

            # Before the new message is added, because that one belongs to the next window
            collector.store_ended(consumer)

            if msg is not None:
                collector.add(msg)

            if not topic_exists:
                logger.info("Topic %s not available yet, retrying in %ds...", topic, int(_TOPIC_RETRY_INTERVAL_SEC))
                consumer.close()
                collector.discard()
                stop_event.wait(_TOPIC_RETRY_INTERVAL_SEC)
                consumer = _create_consumer(kafka_config, group_id, topic, collector)
                paused = False

            # Periodic logging
            current_time = time.time()
            if current_time - last_log_time >= _LOG_INTERVAL_SEC:
                logger.info(
                    "Values collector status: events=%d, stored=%d, windows=%d",
                    collector.events_processed,
                    collector.values_stored,
                    collector.windows_flushed,
                )
                last_log_time = current_time

    finally:
        collector.store_all(consumer)
        collector.discard()
        consumer.close()

        logger.info(
            "Values collector stopped: events=%d, stored=%d, windows=%d",
            collector.events_processed,
            collector.values_stored,
            collector.windows_flushed,
        )
