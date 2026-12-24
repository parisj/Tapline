"""Hand-written stand-ins for the clock, MinIO and Kafka, shared by the aggregation tests."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import urllib3
from confluent_kafka import TopicPartition

from src.domain.events import EventEnvelope, EventType

TOPIC = "tapline.metrics"


class FakeClock:
    """Wall clock that moves only when told to; starts at 12:00:00."""

    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class FakeStorage:
    """In-memory MinIO that can be switched off."""

    def __init__(self) -> None:
        self.buckets = {"aggregates": "custom-aggregates", "metric-values": "custom-metric-values"}
        self.objects: dict[tuple[str, str], bytes] = {}
        self.down = False
        self.writes_until_down: int | None = None

    def _write(self, bucket: str, key: str, data: bytes) -> None:
        if self.writes_until_down is not None:
            self.down = self.down or self.writes_until_down == 0
            self.writes_until_down -= 1
        if self.down:
            msg = "connection refused"
            raise urllib3.exceptions.ProtocolError(msg)
        self.objects[bucket, key] = data

    def store(self, data: bytes, bucket: str, *, mime: str) -> SimpleNamespace:
        key = hashlib.sha256(data).hexdigest()
        self._write(bucket, key, data)
        return SimpleNamespace(full_path=f"{bucket}/{key}")

    def store_with_key(
        self,
        data: bytes,
        bucket: str,
        key: str,
        *,
        mime: str,
        metadata: dict[str, str] | None = None,
    ) -> None:
        self._write(bucket, key, data)

    def recover(self) -> None:
        self.down = False
        self.writes_until_down = None

    @property
    def documents(self) -> list[dict[str, Any]]:
        return [json.loads(data) for data in self.objects.values()]

    @property
    def values(self) -> list[Any]:
        """All stored measurements, sorted; a measurement stored twice shows up twice."""
        return sorted(value for document in self.documents for value in document["values"])


def metric_payload(value: Any, metric_name: str = "score") -> dict[str, Any]:
    return {
        "processor_name": "probe",
        "processor_version": "1.0.0",
        "metric_name": metric_name,
        "value": value,
        "aggregation_mask": 1,
    }


class FakeMessage:
    """A Kafka message; the value is what a producer writes, NaN included."""

    def __init__(self, partition: int, offset: int, value: bytes) -> None:
        self._partition, self._offset, self._value = partition, offset, value

    def error(self) -> None:
        return None

    def headers(self) -> None:
        return None

    def topic(self) -> str:
        return TOPIC

    def partition(self) -> int:
        return self._partition

    def offset(self) -> int:
        return self._offset

    def value(self) -> bytes:
        return self._value


class FakeBroker:
    """Kafka with one topic, two partitions and one consumer group.

    `run` replays a script. Steps: `(partition, value)` produces a metric measured now and delivers it, `(partition,
    value, time)` one measured at another time, bytes are produced as they are on partition 0, `None` is a poll without
    a message, a function runs between two polls. What an earlier consumer has read and not committed is delivered
    again to the next one. The stop event is set when the script ends.
    """

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.log: list[FakeMessage] = []
        self.committed: dict[int, int] = {}
        self.notes: dict[int, str | None] = {}
        self.commit_error: Exception | None = None
        self.stop_event = threading.Event()
        self.script: list[Any] = []
        self.consumers: list[FakeRawConsumer] = []

    def consumer(self, config: dict[str, Any]) -> FakeRawConsumer:
        self.consumers.append(FakeRawConsumer(self))
        return self.consumers[-1]

    def measure(self, partition: int, value: Any, time: object = "now", metric_name: str = "score") -> FakeMessage:
        """Produce what a worker sends. The time may be anything, also what no worker would write."""
        event = EventEnvelope.create(EventType.METRIC_EMITTED, "probe", metric_payload(value, metric_name)).to_dict()
        if time == "now":
            time = self.clock()
        event["timestamp"] = time.isoformat() if isinstance(time, datetime) else time
        return self.produce(partition, json.dumps(event).encode())

    def produce(self, partition: int, value: bytes) -> FakeMessage:
        offset = sum(message.partition() == partition for message in self.log)
        self.log.append(FakeMessage(partition, offset, value))
        return self.log[-1]


class FakeRawConsumer:
    """The part of `confluent_kafka.Consumer` the applications use."""

    def __init__(self, broker: FakeBroker) -> None:
        self._broker = broker
        self._redelivery = self._uncommitted()
        self._on_revoke: Any = None
        self._on_lost: Any = None
        self.paused: set[int] = set()
        self.closed = False

    def _uncommitted(self) -> list[FakeMessage]:
        committed = self._broker.committed
        return [message for message in self._broker.log if message.offset() >= committed.get(message.partition(), 0)]

    def subscribe(
        self,
        topics: list[str],
        *,
        on_assign: Any = None,
        on_revoke: Any = None,
        on_lost: Any = None,
    ) -> None:
        self._on_revoke = on_revoke
        self._on_lost = on_lost

    def rebalance(self) -> None:
        """Take all partitions away and give them back; reading continues at the committed offsets."""
        self._on_revoke(self, self.assignment())
        self._redelivery = self._uncommitted()

    def lose_partitions(self) -> None:
        """Like `rebalance`, but the group has moved on before this consumer could commit."""
        self._on_lost(self, self.assignment())
        self._redelivery = self._uncommitted()

    def poll(self, timeout: float = 1.0) -> FakeMessage | None:
        if self._redelivery:
            return self._redelivery.pop(0)
        script = self._broker.script
        while script and callable(script[0]):
            script.pop(0)()
        if self._redelivery:
            return self._redelivery.pop(0)
        if not script:
            self._broker.stop_event.set()
            return None
        step = script[0]
        if isinstance(step, tuple) and step[0] in self.paused:
            return None
        script.pop(0)
        if step is None:
            return None
        if isinstance(step, bytes):
            return self._broker.produce(0, step)
        return self._broker.measure(*step)

    def committed(self, partitions: list[TopicPartition], timeout: float) -> list[TopicPartition]:
        broker = self._broker
        return [
            TopicPartition(TOPIC, p, broker.committed[p], broker.notes[p] or "") if p in broker.committed else position
            for position in partitions
            for p in (position.partition,)
        ]

    def commit(self, *, offsets: list[TopicPartition], asynchronous: bool) -> list[TopicPartition]:
        if self._broker.commit_error is not None:
            raise self._broker.commit_error
        for position in offsets:
            self._broker.committed[position.partition] = position.offset
            self._broker.notes[position.partition] = position.metadata
        return offsets

    def assignment(self) -> list[TopicPartition]:
        return [TopicPartition(TOPIC, 0), TopicPartition(TOPIC, 1)]

    def pause(self, partitions: list[TopicPartition]) -> None:
        self.paused.update(position.partition for position in partitions)

    def resume(self, partitions: list[TopicPartition]) -> None:
        self.paused.difference_update(position.partition for position in partitions)

    def close(self) -> None:
        self.closed = True
