"""Stand-ins for a Kafka broker, shared by the consumer, producer and worker tests.

``MockCluster`` is the broker librdkafka brings along, so offsets and commits are real. The fakes are for what a healthy
broker does not do on request: refuse a commit, take partitions away, or fail a delivery.
"""

from __future__ import annotations

import json
import time
from collections import deque
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

from confluent_kafka import Consumer, KafkaError, KafkaException, Message, Producer, TopicPartition

from src.domain.events import EventEnvelope, EventType
from src.streaming.config import KafkaConfig, load_kafka_config
from src.streaming.consumer import EventConsumer
from src.streaming.producer import EventProducer

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

PARTITIONS = 4  # what the mock cluster gives every topic it creates


def kafka_config(bootstrap_servers: str = "unused:9092") -> KafkaConfig:
    return replace(load_kafka_config(Path("src/config/kafka.toml")), bootstrap_servers=bootstrap_servers)


def task_created(
    task_id: str, path: str = "/data/image.png", directory_key: str = "inbox", file_hash: str | None = None
) -> EventEnvelope:
    payload = {"task_id": task_id, "directory_key": directory_key, "path": path, "fingerprint": "fp"}
    payload |= {"file_hash": file_hash} if file_hash else {}  # Older messages have none.
    return EventEnvelope.create(EventType.TASK_CREATED, directory_key, payload)


class AssignedConsumer(Consumer):
    """Takes all partitions at once: joining a group takes the mock cluster three seconds."""

    def subscribe(self, topics: list[str], **callbacks: Any) -> None:
        self._partitions = [TopicPartition(topic, p) for topic in topics for p in range(PARTITIONS)]
        self._on_assign = callbacks["on_assign"]

    def poll(self, timeout: float) -> Message | None:
        if self._partitions:
            self.assign(self._partitions)
            self._on_assign(self, self._partitions)
            self._partitions = []
        return super().poll(timeout)


class MockCluster:
    """A real, in-process broker."""

    def __init__(self) -> None:
        self._client = Producer({"test.mock.num.brokers": 1, "log_level": 0})
        brokers = self._client.list_topics(timeout=5).brokers.values()
        # An idempotent producer first asks the mock cluster for an id, which takes it a second
        self.config = replace(
            kafka_config(",".join(f"{b.host}:{b.port}" for b in brokers)),
            producer_enable_idempotence=False,
        )

    def put(self, topic: str, value: EventEnvelope | bytes, partition: int = 0) -> None:
        raw = value if isinstance(value, bytes) else value.to_json().encode()
        self._client.produce(topic, value=raw, partition=partition)
        assert self._client.flush(5) == 0

    def committed(self, topic: str, group_id: str | None = None) -> dict[int, int]:
        """The committed offset of every partition that has one."""
        client = self._consumer(group_id or self.config.consumer_group_id)
        try:
            found = client.committed([TopicPartition(topic, p) for p in range(PARTITIONS)], timeout=5)
        finally:
            client.close()
        return {tp.partition: tp.offset for tp in found if tp.offset >= 0}

    def _consumer(self, group_id: str) -> Consumer:
        return Consumer(
            {
                "bootstrap.servers": self.config.bootstrap_servers,
                "group.id": group_id,
                "enable.auto.commit": False,
                "log_level": 0,
            },
        )


class FakeMessage:
    """A consumed message, or the error a poll returned instead of one."""

    def __init__(
        self,
        value: bytes | None = None,
        *,
        topic: str = "tasks",
        partition: int = 0,
        offset: int = 0,
        error: KafkaError | None = None,
    ) -> None:
        self._value, self._topic, self._partition = value, topic, partition
        self._offset, self._error = offset, error

    def value(self) -> bytes | None:
        return self._value

    def topic(self) -> str:
        return self._topic

    def partition(self) -> int:
        return self._partition

    def offset(self) -> int:
        return self._offset

    def key(self) -> None:
        return None

    def headers(self) -> None:
        return None

    def error(self) -> KafkaError | None:
        return self._error


class FakeConsumerClient:
    """Stands in for ``confluent_kafka.Consumer``. A callable in the script runs inside poll, like a rebalance."""

    def __init__(self, script: list[FakeMessage | Callable[[], FakeMessage | None]]) -> None:
        self._script = deque(script)
        self._callbacks: dict[str, Any] = {}
        self._assigned = False
        self.commits: list[dict[tuple[str, int], int]] = []
        self.commit_attempts = 0
        self.refuse_commits = False
        self.away = False
        self.coordinator_checks = 0
        self.refused_partitions: set[int] = set()
        self.assigned = set(range(PARTITIONS))
        self.paused: set[int] = set()

    def subscribe(self, topics: list[str], **callbacks: Any) -> None:
        self._topic = topics[0]
        self._callbacks = callbacks

    def poll(self, timeout: float) -> FakeMessage | None:
        if not self._assigned:
            self._assigned = True
            self._callbacks["on_assign"](self, [])
        if not self._script:
            time.sleep(0.001)
            return None
        step = self._script.popleft()
        if isinstance(step, FakeMessage):
            return step
        return step()

    def committed(self, partitions: list[TopicPartition], timeout: float) -> list[TopicPartition]:
        self.coordinator_checks += 1
        if self.away:
            raise KafkaException(KafkaError(KafkaError._TIMED_OUT))
        return partitions

    def commit(self, *, offsets: list[TopicPartition], asynchronous: bool) -> list[TopicPartition]:
        assert not asynchronous
        assert not self.away, "this commit would block for as long as the broker is away"
        self.commit_attempts += 1
        if self.refuse_commits:
            raise KafkaException(KafkaError(KafkaError.REBALANCE_IN_PROGRESS))
        accepted = [tp for tp in offsets if tp.partition not in self.refused_partitions]
        self.commits.append({(tp.topic, tp.partition): tp.offset for tp in accepted})
        return [tp if tp in accepted else _refused(tp) for tp in offsets]

    def assignment(self) -> list[TopicPartition]:
        return [TopicPartition(self._topic, p) for p in sorted(self.assigned)]

    def pause(self, partitions: list[TopicPartition]) -> None:
        self.paused |= {tp.partition for tp in partitions}

    def resume(self, partitions: list[TopicPartition]) -> None:
        self.paused -= {tp.partition for tp in partitions}

    def revoke(self, *partitions: int) -> None:
        self._callbacks["on_revoke"](self, [TopicPartition(self._topic, p) for p in partitions])
        self.assigned -= set(partitions)

    def lose(self, *partitions: int) -> None:
        self._callbacks["on_lost"](self, [TopicPartition(self._topic, p) for p in partitions])
        self.assigned -= set(partitions)

    def gain(self, *partitions: int) -> None:
        self.assigned |= set(partitions)

    def assert_nothing_committed(self) -> None:
        assert self.commits == []

    def close(self) -> None:
        """Closing gives all partitions back, like the real client."""
        self.revoke(*range(PARTITIONS))


class _RefusedPartition:
    """A TopicPartition with an error, which confluent_kafka does not let a test create."""

    def __init__(self, tp: TopicPartition) -> None:
        self.topic, self.partition, self.offset = tp.topic, tp.partition, tp.offset
        self.error = KafkaError(KafkaError.NOT_COORDINATOR)


def _refused(tp: TopicPartition) -> Any:
    return _RefusedPartition(tp)


def event_consumer(client: FakeConsumerClient, **options: Any) -> EventConsumer:
    with patch("src.streaming.consumer.Consumer", return_value=client):
        return EventConsumer(kafka_config(), topics=["tasks"], **options)


def handed_out(consumer: EventConsumer, polls: int) -> Iterator[str]:
    """Task ids of the events that ``polls`` polls return."""
    for _ in range(polls):
        event = consumer.poll(timeout=1.0)
        if event is not None:
            yield event.payload["task_id"]


class FakeProducerClient:
    """Stands in for ``confluent_kafka.Producer``: messages wait in a local queue until a poll settles them."""

    def __init__(self, capacity: int = 1000) -> None:
        self.capacity = capacity
        self.failing_topics: set[str] = set()
        self.stalled = False
        self.delivered: list[tuple[str, dict[str, Any]]] = []
        self.keys: dict[str, bytes] = {}  # by event id, without the audit log, which has none
        self._queue: deque[dict[str, Any]] = deque()

    def produce(self, **message: Any) -> None:
        if len(self._queue) >= self.capacity:
            msg = "Local: Queue full"
            raise BufferError(msg)
        self._queue.append(message)

    def poll(self, timeout: float) -> int:
        settled = 0
        while self._queue and not self.stalled and (settled == 0 or timeout > 0):
            message = self._queue.popleft()
            failed = message["topic"] in self.failing_topics
            if not failed:
                event = json.loads(message["value"])
                self.delivered.append((message["topic"], event))
                if "key" in message:
                    self.keys[event["event_id"]] = message["key"]
            error = KafkaError(KafkaError._MSG_TIMED_OUT) if failed else None
            message["callback"](error, FakeMessage(topic=message["topic"]))
            settled += 1
        return settled

    def flush(self, timeout: float) -> int:
        self.poll(max(timeout, 1.0))
        return len(self._queue)


def event_producer(client: FakeProducerClient) -> EventProducer:
    with patch("src.streaming.producer.Producer", return_value=client):
        return EventProducer(kafka_config())
