"""Kafka consumer for event streaming.

The EventConsumer provides:
- Holding the partitions while the caller is busy for long
- Offset commit for processed messages only, on every partition
- Partition-aware consumption
- Backpressure integration
- OpenTelemetry tracing and Prometheus metrics
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import TYPE_CHECKING, NamedTuple, Self

from confluent_kafka import Consumer, KafkaError, KafkaException, Message, TopicPartition

from src.domain.events import EventEnvelope
from src.observability.availability import get_tracer
from src.observability.availability import is_available as _obs_available
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from types import TracebackType

    from src.streaming.config import KafkaConfig

from src.streaming.config import build_security_config

logger = get_logger(__name__)

_OBSERVABILITY_AVAILABLE = _obs_available()

if _OBSERVABILITY_AVAILABLE:
    from src.observability.correlation import propagate_from_kafka_headers
    from src.observability.metrics import (
        KAFKA_CONSUME_ERRORS,
        KAFKA_MESSAGES_CONSUMED,
    )


COORDINATOR_TIMEOUT_SEC = 5.0
_NOTE_ATTEMPTS = 3


def check_coordinator(client: Consumer, partitions: list[TopicPartition]) -> None:
    """Make sure that Kafka answers, right before a synchronous commit.

    A commit has no timeout: without a broker it blocks for session.timeout.ms (30 s), and with one that accepts
    connections and stays silent for minutes. This request has a timeout.

    Raises:
        KafkaException: No answer within COORDINATOR_TIMEOUT_SEC

    """
    client.committed(partitions, timeout=COORDINATOR_TIMEOUT_SEC)


def offset_with_note(topic: str, partition: int, offset: int, note: str) -> TopicPartition:
    """Return an offset to commit, with a note that Kafka keeps with it."""
    return TopicPartition(topic, partition, offset, note)  # type: ignore[call-arg]  # missing in the stubs


def committed_note(client: Consumer, topic: str, partition: int) -> str:
    """Return the note Kafka keeps with the committed offset of a partition, empty when there is none.

    Raises:
        KafkaException: Kafka does not answer. Going on without the note could repeat finished work.

    """
    for attempt in range(1, _NOTE_ATTEMPTS + 1):
        try:
            [found] = client.committed([TopicPartition(topic, partition)], timeout=COORDINATOR_TIMEOUT_SEC)
            if found.error is not None:
                raise KafkaException(found.error)
        except KafkaException:
            if attempt == _NOTE_ATTEMPTS:
                raise
        else:
            return found.metadata or ""
    raise AssertionError  # the last attempt returns or raises


class MessagePosition(NamedTuple):
    """Where a message sits in Kafka."""

    topic: str
    partition: int
    offset: int


class EventConsumer:
    """Kafka consumer for callers that take their time.

    Delivery is at least once. An offset is committed only for messages the caller has marked as processed, also when
    the consumer closes or a partition is taken away, so an unmarked message is read again. Call ``mark_processed``
    only when everything the message caused is stored or acknowledged.

    Kafka takes the partitions away from a consumer that does not poll for ``max.poll.interval.ms``. A caller that is
    busy for longer calls ``hold`` again and again meanwhile.

    Messages that cannot be decoded are logged with their position, counted and skipped.

    Usage:
        with EventConsumer(config, topics=["tapline.tasks"]) as consumer:
            for event in consumer:
                process(event)
                consumer.mark_processed()
                consumer.commit_processed()  # or less often: one call covers all partitions
    """

    def __init__(
        self,
        config: KafkaConfig,
        topics: list[str],
        group_id: str | None = None,
        on_assign_callback: Callable[[list[TopicPartition]], None] | None = None,
        before_revoke: Callable[[EventConsumer], None] | None = None,
        on_lost: Callable[[], None] | None = None,
        decode: Callable[[str], EventEnvelope] = EventEnvelope.from_json,
    ) -> None:
        """Subscribe to the topics.

        Args:
            config: Kafka settings
            topics: Topics to read
            group_id: Consumer group; defaults to the one in the settings
            on_assign_callback: Called when partitions are assigned
            before_revoke: Called inside ``poll`` before the marked offsets of revoked partitions are committed. A
                caller that holds unmarked messages in memory finishes and marks them here, and forgets the rest.
            on_lost: Called inside ``poll`` when partitions already belong to someone else. A caller that holds
                messages in memory forgets them here.
            decode: Makes an event of the text of a message. A message for which it raises is skipped.

        """
        self._decode_text = decode
        self._before_revoke = before_revoke
        self._on_lost_callback = on_lost
        self._config = config
        self._topics = topics
        self._group_id = group_id or config.consumer_group_id
        self._on_assign_callback = on_assign_callback

        consumer_config: dict[str, str | int | bool] = {
            "bootstrap.servers": config.bootstrap_servers,
            "client.id": f"{config.client_id}-consumer",
            "group.id": self._group_id,
            "auto.offset.reset": config.consumer_auto_offset_reset,
            "enable.auto.commit": config.consumer_enable_auto_commit,
            # Without this, librdkafka counts a message as processed as soon as poll returns it
            "enable.auto.offset.store": False,
            "session.timeout.ms": config.consumer_session_timeout_ms,
            "heartbeat.interval.ms": config.consumer_heartbeat_interval_ms,
            "max.poll.interval.ms": config.consumer_max_poll_interval_ms,
            # Cooperative-sticky: workers keep their partitions during rebalance,
            # only orphaned partitions get reassigned (prevents stop-the-world)
            "partition.assignment.strategy": config.consumer_partition_assignment_strategy,
        }

        # Add security config (TLS/SASL) and connection timeouts
        security_config = build_security_config(config)
        consumer_config.update(security_config)

        self._consumer = Consumer(consumer_config)  # type: ignore[arg-type]
        self._consumer.subscribe(
            topics,
            on_assign=self._on_assign,
            on_revoke=self._on_revoke,
            on_lost=self._on_lost,
        )

        self._closed = False
        self._stop = threading.Event()
        self._current_message: Message | None = None
        self._paused_partitions: set[tuple[str, int]] = set()
        self._partitions_assigned = threading.Event()
        self._held: set[tuple[str, int]] = set()  # paused by hold(), until the next poll
        self._waiting: deque[Message] = deque()  # received by hold(), for the next polls

        # Per partition, the offset after the last message that was returned, processed, and committed
        self._returned: dict[tuple[str, int], int] = {}
        self._processed: dict[tuple[str, int], int] = {}
        self._committed: dict[tuple[str, int], tuple[int, str]] = {}
        self._notes: dict[tuple[str, int], str] = {}  # kept by Kafka with the processed offset

        # Statistics
        self._messages_consumed = 0
        self._commits = 0
        self._errors = 0

        # Get tracer if available
        self._tracer = get_tracer(__name__) if _OBSERVABILITY_AVAILABLE else None

        logger.info(
            "EventConsumer initialized: group=%s, topics=%s",
            self._group_id,
            topics,
        )

    def _on_assign(self, consumer: Consumer, partitions: list[TopicPartition]) -> None:
        """Callback when partitions are assigned."""
        partition_info = [(p.topic, p.partition) for p in partitions]
        logger.info("Partitions assigned: %s", partition_info)

        # Signal that partitions have been assigned
        self._partitions_assigned.set()

        # Call external callback if provided
        if self._on_assign_callback:
            try:
                self._on_assign_callback(partitions)
            except Exception as e:
                logger.warning("on_assign_callback failed: %s", e)

    def _on_revoke(self, consumer: Consumer, partitions: list[TopicPartition]) -> None:
        """Commit what was processed on the revoked partitions, then forget them: they belong to someone else now."""
        revoked = {(p.topic, p.partition) for p in partitions}
        logger.info("Partitions revoked: %s", sorted(revoked))
        # close() has committed already, and a second commit while the client shuts down can abort librdkafka
        if not self._closed:
            if self._before_revoke:
                self._before_revoke(self)
            try:
                self._commit(revoked)
            except KafkaException as e:
                logger.warning("Commit during revoke failed, the next owner repeats the work: %s", e)
        self._forget(revoked)

    def _on_lost(self, consumer: Consumer, partitions: list[TopicPartition]) -> None:
        """Forget partitions that another consumer already owns. It is too late to commit them."""
        lost = {(p.topic, p.partition) for p in partitions}
        logger.warning("Partitions lost, their uncommitted work is repeated elsewhere: %s", sorted(lost))
        if self._on_lost_callback:
            self._on_lost_callback()
        self._forget(lost)

    def _forget(self, partitions: set[tuple[str, int]]) -> None:
        # The client remembers a pause also for a partition that goes and comes back
        if not self._closed:
            self._release(partitions)
        self._waiting = deque(m for m in self._waiting if (m.topic(), m.partition()) not in partitions)
        for offsets in (self._returned, self._processed, self._committed, self._notes):
            for partition in partitions:
                offsets.pop(partition, None)

    def poll(self, timeout: float = 1.0) -> EventEnvelope | None:
        """Poll for a single message.

        Args:
            timeout: Maximum time to wait in seconds

        Returns:
            The next event. None if there was none, if the message could not be decoded, or if the broker reported an
            error the client recovers from by itself.

        Raises:
            KafkaException: The client reported a fatal error and cannot be used any more

        """
        self._release(self._held)
        polled_msg = self._waiting.popleft() if self._waiting else self._receive(timeout)
        if polled_msg is None:
            return None

        self._messages_consumed += 1

        # Record metrics
        if _OBSERVABILITY_AVAILABLE:
            KAFKA_MESSAGES_CONSUMED.labels(
                topic=polled_msg.topic(),
                consumer_group=self._group_id,
            ).inc()

        try:
            event = self._decode(polled_msg)
        # Whatever is wrong with the content, reading it again gives the same result
        except Exception as e:
            self._skip(polled_msg, e)
            return None

        self._current_message = polled_msg
        position = _position(polled_msg)
        self._returned[position.topic, position.partition] = position.offset + 1
        return event

    def hold(self) -> None:
        """Show Kafka that this consumer is alive, without taking on more work.

        All partitions are paused until the next ``poll``. Partitions can still move to another consumer meanwhile;
        ``is_current_ours`` tells.

        Raises:
            KafkaException: The client reported a fatal error and cannot be used any more

        """
        free = set(self.get_assignment()) - self._held - self._paused_partitions
        if free:
            self._consumer.pause([TopicPartition(*partition) for partition in sorted(free)])
            self._held |= free
        # A partition that was assigned a moment ago is not paused yet, so a message can come anyway
        message = self._receive(timeout=0)
        if message is not None:
            self._waiting.append(message)

    def _release(self, partitions: set[tuple[str, int]]) -> None:
        """Resume those of the partitions that ``hold`` has paused."""
        held = self._held & partitions
        if held:
            self._consumer.resume([TopicPartition(*partition) for partition in sorted(held)])
            self._held -= held

    def _receive(self, timeout: float) -> Message | None:
        """Return the next message of the client, or None if there was none or an error it recovers from."""
        if self._closed:
            msg = "Consumer is closed"
            raise RuntimeError(msg)

        polled_msg = self._consumer.poll(timeout=timeout)
        if polled_msg is None:
            return None

        error = polled_msg.error()
        if error is not None:
            if error.code() == KafkaError._PARTITION_EOF:  # type: ignore[attr-defined]
                logger.debug(
                    "Reached end of partition: topic=%s, partition=%s",
                    polled_msg.topic(),
                    polled_msg.partition(),
                )
                return None
            # Handle unknown topic/partition gracefully - topic may not exist yet
            if error.code() == KafkaError.UNKNOWN_TOPIC_OR_PART:  # type: ignore[attr-defined]
                logger.warning(
                    "Topic not available yet: %s (will retry)",
                    polled_msg.topic() or "unknown",
                )
                return None
            self._errors += 1
            logger.error("Consumer error: %s", error)

            # Record error metrics
            if _OBSERVABILITY_AVAILABLE:
                KAFKA_CONSUME_ERRORS.labels(
                    topic=polled_msg.topic() or "unknown",
                    error_type=str(error.code()),
                ).inc()

            if error.fatal():
                raise KafkaException(error)
            return None
        return polled_msg

    def _decode(self, message: Message) -> EventEnvelope:
        # Extract and propagate correlation ID from headers
        if _OBSERVABILITY_AVAILABLE:
            propagate_from_kafka_headers(message.headers())  # type: ignore[arg-type]

        value = message.value()
        if value is None:
            msg = "message has no value"
            raise ValueError(msg)
        return self._decode_text(value.decode("utf-8"))

    def _skip(self, message: Message, reason: Exception) -> None:
        """Record a message that cannot be decoded. It stays in the topic, at the position in the log."""
        position = _position(message)
        logger.error(
            "Skipped a message that cannot be decoded: topic=%s, partition=%s, offset=%s, error=%r",
            position.topic,
            position.partition,
            position.offset,
            reason,
        )
        self._errors += 1
        if _OBSERVABILITY_AVAILABLE:
            KAFKA_CONSUME_ERRORS.labels(topic=position.topic, error_type="deserialization_error").inc()

        # Step over it, unless that would commit an earlier message that is still being processed
        partition = (position.topic, position.partition)
        if self._processed.get(partition) == self._returned.get(partition):
            self._returned[partition] = self._processed[partition] = position.offset + 1

    def __iter__(self) -> Iterator[EventEnvelope]:
        """Iterate over messages until stopped."""
        while not self._stop.is_set() and not self._closed:
            event = self.poll(timeout=1.0)
            if event is not None:
                yield event

    @property
    def position(self) -> MessagePosition | None:
        """Position of the most recently returned event, to mark it as processed later."""
        return None if self._current_message is None else _position(self._current_message)

    def committed_note(self, topic: str, partition: int) -> str:
        """Return the note that was given to ``mark_processed`` with the committed offset, by whichever consumer."""
        return committed_note(self._consumer, topic, partition)

    def mark_processed(self, position: MessagePosition | None = None, note: str = "") -> None:
        """Mark a message as processed, together with all earlier ones in its partition.

        Nothing is sent to Kafka before ``commit_processed``, ``close`` or a rebalance. A message from a partition
        that was taken away since is ignored.

        Args:
            position: The message; defaults to the most recently returned event
            note: Kafka keeps it with the offset, for the next consumer of the partition

        """
        position = position or self.position
        if position is None:
            return
        partition = (position.topic, position.partition)
        if partition in self._returned:
            self._processed[partition] = max(position.offset + 1, self._processed.get(partition, 0))
            self._notes[partition] = note

    @property
    def is_current_ours(self) -> bool:
        """Whether the partition of the most recently returned event is still here. If not, someone reads it again."""
        position = self.position
        return position is not None and (position.topic, position.partition) in self._returned

    def commit_processed(self) -> None:
        """Commit the marked offsets of every partition and wait for the broker to confirm.

        Raises:
            KafkaException: The commit failed. The marks are kept, so the next call tries again.

        """
        self._commit(set(self._processed))

    def _commit(self, partitions: set[tuple[str, int]]) -> None:
        due = {p: (self._processed[p], self._notes.get(p, "")) for p in partitions & self._processed.keys()}
        offsets = [offset_with_note(*p, *mark) for p, mark in due.items() if self._committed.get(p) != mark]
        if not offsets:
            return

        check_coordinator(self._consumer, offsets)
        results = self._consumer.commit(offsets=offsets, asynchronous=False) or []
        refused = [tp.error for tp in results if tp.error is not None]
        accepted = [(tp.topic, tp.partition) for tp in results if tp.error is None]
        self._committed.update({partition: due[partition] for partition in accepted})
        if refused:
            raise KafkaException(refused[0])
        self._commits += 1

    def pause_current(self) -> None:
        """Pause consumption from current message's partition.

        Use this when processing a slow job to prevent consumer
        timeout while still allowing other partitions to be consumed.
        """
        if self._current_message is None:
            return

        topic = self._current_message.topic()
        partition = self._current_message.partition()
        if topic is None or partition is None:
            return

        tp = TopicPartition(topic, partition)
        self._consumer.pause([tp])
        self._paused_partitions.add((tp.topic, tp.partition))

        logger.info(
            "Paused partition: topic=%s, partition=%s",
            tp.topic,
            tp.partition,
        )

    def resume_current(self) -> None:
        """Resume consumption from paused partition."""
        if self._current_message is None:
            return

        topic = self._current_message.topic()
        partition = self._current_message.partition()
        if topic is None or partition is None:
            return

        tp = TopicPartition(topic, partition)
        self._consumer.resume([tp])
        self._paused_partitions.discard((tp.topic, tp.partition))

        logger.info(
            "Resumed partition: topic=%s, partition=%s",
            tp.topic,
            tp.partition,
        )

    def pause_partition(self, topic: str, partition: int) -> None:
        """Pause a specific partition."""
        tp = TopicPartition(topic, partition)
        self._consumer.pause([tp])
        self._paused_partitions.add((topic, partition))
        logger.info("Paused partition: topic=%s, partition=%s", topic, partition)

    def resume_partition(self, topic: str, partition: int) -> None:
        """Resume a specific partition."""
        tp = TopicPartition(topic, partition)
        self._consumer.resume([tp])
        self._paused_partitions.discard((topic, partition))
        logger.info("Resumed partition: topic=%s, partition=%s", topic, partition)

    def resume_all(self) -> None:
        """Resume all paused partitions."""
        if not self._paused_partitions:
            return

        tps = [TopicPartition(topic, partition) for topic, partition in self._paused_partitions]
        self._consumer.resume(tps)
        self._paused_partitions.clear()
        logger.info("Resumed all paused partitions")

    def get_assignment(self) -> list[tuple[str, int]]:
        """Get current partition assignment."""
        partitions = self._consumer.assignment()
        return [(p.topic, p.partition) for p in partitions]

    def wait_for_assignment(self, timeout: float = 30.0) -> bool:
        """Wait for partition assignment.

        Args:
            timeout: Maximum time to wait in seconds

        Returns:
            True if partitions were assigned, False if timeout

        """
        return self._partitions_assigned.wait(timeout=timeout)

    def get_paused_partitions(self) -> set[tuple[str, int]]:
        """Get set of paused partitions."""
        return self._paused_partitions.copy()

    def stop(self) -> None:
        """Signal consumer to stop iteration."""
        self._stop.set()

    def close(self) -> None:
        """Close consumer gracefully."""
        if self._closed:
            return

        self._closed = True
        self._stop.set()

        try:
            self.commit_processed()
        except KafkaException as e:
            logger.warning("Final commit failed, the work since the last one is repeated: %s", e)

        self._consumer.close()

        logger.info(
            "EventConsumer closed: consumed=%d, commits=%d, errors=%d",
            self._messages_consumed,
            self._commits,
            self._errors,
        )

    @property
    def stats(self) -> dict[str, int]:
        """Get consumer statistics."""
        return {
            "consumed": self._messages_consumed,
            "committed": self._commits,
            "errors": self._errors,
            "paused_partitions": len(self._paused_partitions),
        }

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()


def _position(message: Message) -> MessagePosition:
    topic, partition, offset = message.topic(), message.partition(), message.offset()
    if topic is None or partition is None or offset is None:
        msg = "A consumed message always has a position"
        raise ValueError(msg)
    return MessagePosition(topic, partition, offset)


class BatchEventConsumer:
    """Batch-oriented consumer for high-throughput scenarios.

    Consumes messages in batches and provides batch-level commit.
    """

    def __init__(
        self,
        config: KafkaConfig,
        topics: list[str],
        batch_size: int = 100,
        batch_timeout: float = 1.0,
        group_id: str | None = None,
    ) -> None:
        self._config = config
        self._topics = topics
        self._batch_size = batch_size
        self._batch_timeout = batch_timeout
        self._group_id = group_id or config.consumer_group_id

        consumer_config: dict[str, str | int | bool] = {
            "bootstrap.servers": config.bootstrap_servers,
            "client.id": f"{config.client_id}-batch-consumer",
            "group.id": self._group_id,
            "auto.offset.reset": config.consumer_auto_offset_reset,
            "enable.auto.commit": False,
            "session.timeout.ms": config.consumer_session_timeout_ms,
            "heartbeat.interval.ms": config.consumer_heartbeat_interval_ms,
            "max.poll.interval.ms": config.consumer_max_poll_interval_ms,
            "partition.assignment.strategy": config.consumer_partition_assignment_strategy,
        }

        # Add security config (TLS/SASL) and connection timeouts
        security_config = build_security_config(config)
        consumer_config.update(security_config)

        self._consumer = Consumer(consumer_config)  # type: ignore[arg-type]
        self._consumer.subscribe(topics)
        self._closed = False
        self._stop = threading.Event()

        logger.info(
            "BatchEventConsumer initialized: group=%s, topics=%s, batch_size=%d",
            self._group_id,
            topics,
            batch_size,
        )

    def poll_batch(self) -> list[EventEnvelope]:
        """Poll for a batch of messages.

        Returns:
            List of EventEnvelopes (may be empty if timeout)

        """
        if self._closed:
            msg = "Consumer is closed"
            raise RuntimeError(msg)

        batch: list[EventEnvelope] = []
        start_time = time.time()

        while len(batch) < self._batch_size:
            remaining = self._batch_timeout - (time.time() - start_time)
            if remaining <= 0:
                break

            polled_msg = self._consumer.poll(timeout=min(remaining, 0.1))
            if polled_msg is None:
                continue

            err = polled_msg.error()
            if err is not None:
                if err.code() != KafkaError._PARTITION_EOF:  # type: ignore[attr-defined]
                    logger.error("Consumer error: %s", err)
                continue

            try:
                msg_value = polled_msg.value()
                if msg_value is None:
                    continue
                value = msg_value.decode("utf-8")
                event = EventEnvelope.from_json(value)
                batch.append(event)
            except Exception as e:
                logger.exception("Failed to deserialize message: %s", e)

        return batch

    def commit(self) -> None:
        """Commit all consumed offsets."""
        try:
            self._consumer.commit(asynchronous=False)
        except KafkaException as e:
            logger.exception("Failed to commit: %s", e)
            raise

    def stop(self) -> None:
        """Signal consumer to stop."""
        self._stop.set()

    def close(self) -> None:
        """Close consumer gracefully."""
        if self._closed:
            return

        self._closed = True
        self._stop.set()

        # Only commit if we have consumed messages
        try:
            positions = self._consumer.position(self._consumer.assignment())
            has_positions = any(p.offset >= 0 for p in positions)
            if has_positions:
                self._consumer.commit(asynchronous=False)
        except KafkaException as e:
            logger.debug("Final commit on close failed (expected if no messages consumed): %s", e)

        self._consumer.close()
        logger.info("BatchEventConsumer closed")

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()
