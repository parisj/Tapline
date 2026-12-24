"""Stores the history of events: reads the audit topic and continues the chain in the storage (``src/audit``).

How far Kafka was read is part of the stored log, so there is nothing else that could contradict it: after a kill at any
moment the recorder goes on behind the last stored event. Nothing is committed to Kafka. While the storage is away the
events wait in Kafka, for as long as Kafka keeps them.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from confluent_kafka import OFFSET_BEGINNING, Consumer, KafkaError, KafkaException, TopicPartition
from minio.error import MinioException
from urllib3.exceptions import HTTPError

from src.audit.chain import Kind
from src.audit.log import AuditLog, digest
from src.storage.minio_service import ConflictError
from src.streaming.config import build_security_config
from src.utils.logging import get_logger

if TYPE_CHECKING:
    import threading

    from confluent_kafka import Message

    from src.storage.minio_service import MinioStorageService
    from src.streaming.config import KafkaConfig

logger = get_logger("pipeline.app.audit_recorder")

SAVE_SECONDS = 5.0  # An object that grows is written again each time, so not after every event.
RETRY_SECONDS = 5.0
_POLL_SECONDS = 1.0
_KAFKA_SECONDS = 5.0
_NEW_TOPIC = "The topic was created anew. What it had before and was not stored is lost"
# What can go wrong between here and the storage. RuntimeError is what the storage service raises after its attempts.
_NOT_STORED = (ConflictError, MinioException, HTTPError, OSError, RuntimeError)


def take(log: AuditLog, message: Message) -> bool:
    """Add a message to the log. Returns False when Kafka has to be read again, from the positions in the log."""
    partition, offset, value = message.partition(), message.offset(), message.value()
    if partition is None or offset is None:
        return True
    content = value.encode() if isinstance(value, str) else value or b""
    last = log.positions.get(partition)
    if last is not None and offset < last.offset:
        return False  # That says nothing yet. What stands at the last position does.
    if last is not None and offset == last.offset:
        # After a start the last stored message is read once more. When another one is there, the topic is not the same.
        if digest(content.decode("utf-8", "surrogateescape")) == last.digest:
            return True
        log.note(Kind.NEW_TOPIC, partition, _NEW_TOPIC)
        return False
    if last is not None and offset > last.offset + 1:
        missing = offset - last.offset - 1
        log.note(Kind.MISSING, partition, f"Kafka had deleted {missing} events before they were stored", missing)
    log.add(partition, offset, content)
    return True


class _Recorder:
    """Keeps the log and the position in Kafka together. After any problem it forgets both and starts over."""

    def __init__(self, storage: MinioStorageService, topic: str) -> None:
        self._storage = storage
        self._topic = topic
        self._partitions: list[int] = []
        self._log: AuditLog | None = None
        self._try_at = 0.0
        self._save_at = 0.0

    def on_assign(self, consumer: Consumer, partitions: list[TopicPartition]) -> None:
        self._partitions = [partition.partition for partition in partitions]
        self._start_over(consumer, wait=0.0)

    def on_revoke(self, _consumer: Consumer, _partitions: list[TopicPartition]) -> None:
        """Forget what is not stored. Whoever gets the partitions reads it again."""
        self._partitions = []
        self._log = None

    def step(self, consumer: Consumer, message: Message | None) -> None:
        """Take in one message, and store what waits when it is time."""
        now = time.monotonic()
        try:
            if self._log is None:
                if self._partitions and now >= self._try_at:
                    self._open(consumer)
                return  # A message from before is read again, from the right position.
            if message is not None:
                if not self._log.unsaved:
                    self._save_at = now + SAVE_SECONDS
                if not take(self._log, message):
                    self._log.save()
                    self._start_over(consumer, wait=0.0)
                    return
            if self._log.unsaved and now >= self._save_at:
                self._log.save()
        except ConflictError as error:
            logger.warning("The history of events was continued by someone else, reading its end again: %s", error)
            self._start_over(consumer, wait=RETRY_SECONDS)
        except KafkaException as error:
            logger.warning("Kafka does not say where the audit topic ends, asking again: %s", error)
            self._start_over(consumer, wait=RETRY_SECONDS)
        except _NOT_STORED as error:
            logger.error("Events cannot be stored and wait in Kafka, trying again in %.0f s: %s", RETRY_SECONDS, error)  # noqa: TRY400  it repeats
            self._start_over(consumer, wait=RETRY_SECONDS)

    def finish(self) -> None:
        """Store what waits. What cannot be stored is read again after the next start."""
        if self._log is None:
            return
        try:
            self._log.save()
        except _NOT_STORED as error:
            logger.warning("The last events are not stored; they are read again after the next start: %s", error)

    def _open(self, consumer: Consumer) -> None:
        log = AuditLog.open(self._storage)
        for one in self._partitions:
            # A topic that ends before the last stored message is another one. Reading there would just wait.
            if one in log.positions:
                _, end = consumer.get_watermark_offsets(TopicPartition(self._topic, one), timeout=_KAFKA_SECONDS)
                if end <= log.positions[one].offset:
                    log.note(Kind.NEW_TOPIC, one, _NEW_TOPIC)
        # From the last stored message on, not behind it, to see whether it is still there: see ``take``.
        places = [
            TopicPartition(self._topic, one, log.positions[one].offset if one in log.positions else OFFSET_BEGINNING)
            for one in self._partitions
        ]
        consumer.assign(places)
        self._log = log
        self._save_at = time.monotonic() + SAVE_SECONDS
        logger.info("Recording the history of events: %d partitions", len(places))

    def _start_over(self, consumer: Consumer, wait: float) -> None:
        self._log = None
        self._try_at = time.monotonic() + wait
        # Read nothing until the log is open, and go on polling, otherwise Kafka gives the partitions to somebody else.
        # Not with pause() and resume(): the client does what assign() says in another thread, and a resume() that
        # overtakes it makes the client drop every message from then on, without an error.
        consumer.assign([])


def run_audit_recorder(kafka_config: KafkaConfig, storage: MinioStorageService, stop_event: threading.Event) -> None:
    """Record until asked to stop."""
    topic = kafka_config.topic_audit_log
    recorder = _Recorder(storage, topic)
    settings: dict[str, str | int | bool] = {
        "bootstrap.servers": kafka_config.bootstrap_servers,
        "client.id": f"{kafka_config.client_id}-audit-recorder",
        "group.id": f"{kafka_config.consumer_group_id}-audit",
        "auto.offset.reset": "earliest",  # also when Kafka has deleted the position
        "enable.auto.commit": False,
        "session.timeout.ms": kafka_config.consumer_session_timeout_ms,
        "heartbeat.interval.ms": kafka_config.consumer_heartbeat_interval_ms,
        "max.poll.interval.ms": kafka_config.consumer_max_poll_interval_ms,
        "topic.metadata.refresh.interval.ms": 10_000,  # The topic may appear later, with the first event.
        **build_security_config(kafka_config),
    }
    consumer = Consumer(settings)  # type: ignore[arg-type]
    consumer.subscribe([topic], on_assign=recorder.on_assign, on_revoke=recorder.on_revoke, on_lost=recorder.on_revoke)
    try:
        while not stop_event.is_set():
            recorder.step(consumer, _poll(consumer))
        recorder.finish()
    finally:
        consumer.close()


def _poll(consumer: Consumer) -> Message | None:
    message = consumer.poll(min(_POLL_SECONDS, SAVE_SECONDS))
    error = message.error() if message is not None else None
    if error is None:
        return message
    if error.fatal():
        raise KafkaException(error)
    if error.code() != KafkaError.UNKNOWN_TOPIC_OR_PART:  # type: ignore[attr-defined]
        logger.error("Reading the audit topic failed: %s", error)
    return None
