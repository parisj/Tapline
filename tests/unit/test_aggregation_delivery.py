"""Delivery guarantees of the Python aggregation: what is stored, and which offsets are committed when.

The fake consumer replays a script. It keeps offsets like Kafka does, so a second run after a "crash" starts at the
committed ones.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock

import pytest
from confluent_kafka import KafkaException

import src.app.flink_aggregation as fa
from src.app import unstored_windows
from src.domain.events import EventEnvelope, EventType
from src.streaming.consumer import MessagePosition
from tests.unit.aggregation_fakes import TOPIC, FakeClock, FakeStorage, metric_payload
from tests.unit.kafka_doubles import FakeConsumerClient, FakeMessage, kafka_config

Step = tuple[int, float] | Callable[[], None] | None


class FakeConsumer:
    """Implements `MetricConsumer` on a script.

    Steps: `(partition, value)` delivers a metric, `None` is a poll without a message, a function runs between two
    polls. The stop event is set when the script ends.
    """

    def __init__(self, script: list[Step], stop_event: threading.Event, clock: FakeClock) -> None:
        self._script = list(script)
        self._clock = clock
        self._stop_event = stop_event
        self._next_offset = {0: 0, 1: 0}
        self.position: MessagePosition | None = None
        self._marked: dict[int, int] = {}
        self.committed: dict[int, int] = {}
        self.commit_error: Exception | None = None
        self.paused: set[int] = set()
        self.delivered: list[float] = []
        self.closed = False

    def poll(self, timeout: float = 1.0) -> EventEnvelope | None:
        while self._script and callable(self._script[0]):
            self._script.pop(0)()
        if not self._script:
            self._stop_event.set()
            return None
        step = self._script[0]
        if isinstance(step, tuple) and step[0] in self.paused:
            return None
        self._script.pop(0)
        if step is None:
            return None
        partition, value = step
        self.position = MessagePosition(TOPIC, partition, self._next_offset[partition])
        self._next_offset[partition] += 1
        self.delivered.append(value)
        payload = metric_payload(value)
        return EventEnvelope.create(EventType.METRIC_EMITTED, "probe", payload, timestamp=self._clock())

    def committed_note(self, topic: str, partition: int) -> str:
        return ""

    def mark_processed(self, position: MessagePosition | None = None, note: str = "") -> None:
        position = position or self.position
        assert position is not None
        self._marked[position.partition] = position.offset + 1

    def commit_processed(self) -> None:
        if self.commit_error is not None:
            raise self.commit_error
        self.committed.update(self._marked)

    def get_assignment(self) -> list[tuple[str, int]]:
        return [(TOPIC, 0), (TOPIC, 1)]

    def pause_partition(self, topic: str, partition: int) -> None:
        self.paused.add(partition)

    def resume_all(self) -> None:
        self.paused.clear()

    def close(self) -> None:
        self.commit_processed()
        self.closed = True


class Setup:
    """One aggregation process with its surroundings."""

    def __init__(self) -> None:
        self.clock = FakeClock()
        self.storage = FakeStorage()
        self.producer = MagicMock()
        self.consumer: FakeConsumer

    def run(self, script: list[Step]) -> None:
        stop_event = threading.Event()
        self.consumer = FakeConsumer(script, stop_event, self.clock)
        aggregator = fa.TumblingWindowAggregator(60, self.storage, self.producer, clock=self.clock)
        fa.aggregate_metrics(self.consumer, aggregator, stop_event)

    def next_minute(self) -> None:
        self.clock.advance(60)


@pytest.fixture
def setup(monkeypatch: pytest.MonkeyPatch) -> Setup:
    monkeypatch.setattr(unstored_windows, "RETRY_INTERVAL_SEC", 0.0)
    return Setup()


def test_last_window_is_stored_when_it_ends_without_a_further_measurement(setup: Setup) -> None:
    stored_while_idle: list[float] = []

    setup.run(
        [
            (0, 1.0),
            (0, 2.0),
            None,
            lambda: stored_while_idle.extend(setup.storage.values),
            setup.next_minute,
            None,
            lambda: stored_while_idle.extend(setup.storage.values),
        ],
    )

    assert stored_while_idle == [1.0, 2.0]


def test_offsets_are_committed_after_the_window_is_stored(setup: Setup) -> None:
    seen: list[tuple[dict[int, int], list[float]]] = []

    def look() -> None:
        seen.append((dict(setup.consumer.committed), setup.storage.values))

    setup.run(
        [
            (0, 1.0),
            (1, 2.0),
            (0, 3.0),
            look,
            setup.next_minute,
            (0, 4.0),  # belongs to the next window: stored and committed later
            look,
            setup.next_minute,
            None,
            look,
        ],
    )

    assert seen == [
        ({}, []),
        ({0: 2, 1: 1}, [1.0, 2.0, 3.0]),
        ({0: 3, 1: 1}, [1.0, 2.0, 3.0, 4.0]),
    ]


def test_window_is_kept_during_an_outage_and_stored_once_afterwards(setup: Setup) -> None:
    committed_during_outage: list[dict[int, int]] = []

    def fail() -> None:
        setup.storage.down = True

    setup.run(
        [
            (0, 1.0),
            fail,
            setup.next_minute,
            (0, 2.0),
            setup.next_minute,
            (0, 3.0),
            lambda: committed_during_outage.append(dict(setup.consumer.committed)),
            setup.storage.recover,
            None,
            # Two windows are stored now, the third (value 3.0) is still open
            lambda: committed_during_outage.append(dict(setup.consumer.committed)),
            setup.next_minute,
            None,
            lambda: committed_during_outage.append(dict(setup.consumer.committed)),
        ],
    )

    assert setup.storage.values == [1.0, 2.0, 3.0]
    assert committed_during_outage == [{}, {0: 2}, {0: 3}]
    starts = sorted(document["window_start"] for document in setup.storage.documents)
    assert starts == ["2026-01-01T12:00:00+00:00", "2026-01-01T12:01:00+00:00", "2026-01-01T12:02:00+00:00"]


def test_partly_stored_window_continues_with_the_missing_metrics(setup: Setup) -> None:
    aggregator = fa.TumblingWindowAggregator(60, setup.storage, setup.producer, clock=setup.clock)
    aggregator.add_metric(metric_payload(1.0, "a"), "event-1", setup.clock())
    aggregator.add_metric(metric_payload(2.0, "b"), "event-2", setup.clock())
    setup.next_minute()
    setup.storage.writes_until_down = 1

    aggregator.flush_ended()
    assert setup.storage.values == [1.0]
    assert not aggregator.is_empty

    setup.storage.recover()
    aggregator.flush_ended()
    assert aggregator.is_empty
    assert setup.storage.values == [1.0, 2.0]
    assert setup.producer.publish_aggregate_produced.call_count == 2


def test_nothing_is_committed_when_the_last_flush_fails(setup: Setup) -> None:
    setup.storage.down = True

    setup.run([(0, 1.0), None])

    assert setup.consumer.committed == {}
    assert setup.consumer.closed is True


def test_a_stored_window_is_committed_although_the_next_one_cannot_be_stored(setup: Setup) -> None:
    def fail() -> None:
        setup.storage.down = True

    setup.run([(0, 1.0), setup.next_minute, (0, 2.0), (1, 3.0), fail])

    assert setup.storage.values == [1.0]
    assert setup.consumer.committed == {0: 1}


def test_running_window_is_stored_and_committed_on_stop(setup: Setup) -> None:
    setup.run([(0, 1.0), (1, 2.0)])

    assert setup.storage.values == [1.0, 2.0]
    assert setup.consumer.committed == {0: 1, 1: 1}
    assert setup.consumer.closed is True


def test_equal_measurements_around_a_restart_in_the_same_minute_are_both_kept(setup: Setup) -> None:
    setup.run([(0, 1.0)])
    setup.run([(0, 1.0)])

    assert setup.storage.values == [1.0, 1.0]


def test_failed_commit_is_repeated(setup: Setup) -> None:
    def broker_fails() -> None:
        setup.consumer.commit_error = KafkaException("broker away")

    def broker_returns() -> None:
        setup.consumer.commit_error = None

    committed: list[dict[int, int]] = []

    setup.run(
        [
            (0, 1.0),
            broker_fails,
            setup.next_minute,
            None,
            lambda: committed.append(dict(setup.consumer.committed)),
            broker_returns,
            None,
            lambda: committed.append(dict(setup.consumer.committed)),
        ],
    )

    assert committed == [{}, {0: 1}]
    assert setup.storage.values == [1.0]


class Job:
    """`run_aggregation_job` with its real consumer, on a scripted Kafka client and a fake storage."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.storage = FakeStorage()
        self.stop_event = threading.Event()
        self.client: FakeConsumerClient
        self.client_config: dict[str, Any] = {}
        monkeypatch.setattr(unstored_windows, "RETRY_INTERVAL_SEC", 0.0)
        monkeypatch.setattr(fa, "MinioStorageService", lambda _config: self.storage)
        monkeypatch.setattr(fa, "EventProducer", MagicMock())
        monkeypatch.setattr("src.streaming.consumer.Consumer", self._create_client)

    def _create_client(self, config: dict[str, Any]) -> FakeConsumerClient:
        self.client_config = config
        return self.client

    def run(self, script: list[FakeMessage | Callable[[], None]]) -> None:
        self.client = FakeConsumerClient([*script, self.stop_event.set])
        flink_config = MagicMock(tumbling_size_sec=3600, allowed_lateness_sec=0, kafka_consumer_group="aggregation")
        fa.run_aggregation_job(flink_config, kafka_config(), MagicMock(), self.stop_event)


@pytest.fixture
def job(monkeypatch: pytest.MonkeyPatch) -> Job:
    return Job(monkeypatch)


def _metric(offset: int, value: float, partition: int = 0) -> FakeMessage:
    event = EventEnvelope.create(EventType.METRIC_EMITTED, "probe", metric_payload(value))
    return FakeMessage(event.to_json().encode(), topic=TOPIC, partition=partition, offset=offset)


class TestRebalance:
    def test_the_open_window_is_stored_and_committed_before_the_partitions_move(self, job: Job) -> None:
        job.run([_metric(0, 1.0), _metric(0, 2.0, partition=1), lambda: job.client.revoke(0, 1)])

        assert job.storage.values == [1.0, 2.0]
        assert job.client.commits == [{(TOPIC, 0): 1, (TOPIC, 1): 1}]

    def test_during_an_outage_the_next_owner_reads_the_measurements_again(self, job: Job) -> None:
        job.storage.down = True

        job.run(
            [
                _metric(0, 1.0),
                _metric(0, 2.0, partition=1),
                lambda: job.client.revoke(0, 1),
                lambda: job.client.assert_nothing_committed(),
                job.storage.recover,
                # The next owner happens to be this process; it starts at the committed offsets
                _metric(0, 1.0),
                _metric(0, 2.0, partition=1),
            ],
        )

        assert job.storage.values == [1.0, 2.0]
        assert job.client.commits == [{(TOPIC, 0): 1, (TOPIC, 1): 1}]

    def test_lost_partitions_are_not_stored_twice(self, job: Job) -> None:
        job.run([_metric(0, 1.0), lambda: job.client.lose(0), _metric(0, 1.0), _metric(1, 2.0)])

        assert job.storage.values == [1.0, 2.0]
        assert job.client.commits == [{(TOPIC, 0): 2}]

    def test_a_rebalance_takes_all_partitions(self, job: Job) -> None:
        """A window mixes partitions. If some stayed, their part of a discarded window would be lost."""
        job.run([])

        assert "cooperative" not in job.client_config["partition.assignment.strategy"]


def test_undecodable_message_is_skipped(job: Job) -> None:
    job.run([_metric(0, 1.0), FakeMessage(b"not JSON", topic=TOPIC, offset=1), _metric(2, 2.0)])

    assert job.storage.values == [1.0, 2.0]
    assert job.client.commits == [{(TOPIC, 0): 3}]


def test_failed_announcement_does_not_store_the_window_again(setup: Setup) -> None:
    setup.producer.publish_aggregate_produced.side_effect = BufferError("queue full")

    setup.run([(0, 1.0), setup.next_minute, None, None])

    assert setup.storage.values == [1.0]
    assert setup.producer.publish_aggregate_produced.call_count == 1
    assert setup.consumer.committed == {0: 1}


def test_reading_stops_at_the_limit_and_continues_after_the_outage(
    setup: Setup,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(unstored_windows, "MAX_BUFFERED_MEASUREMENTS", 3)
    delivered_in_outage: list[float] = []

    setup.storage.down = True
    aggregator = fa.TumblingWindowAggregator(60, setup.storage, setup.producer, clock=setup.clock)
    stop_event = threading.Event()
    idle_polls = 0

    class BlockedConsumer(FakeConsumer):
        def poll(self, timeout: float = 1.0) -> EventEnvelope | None:
            nonlocal idle_polls
            event = super().poll(timeout)
            if event is None and self.paused:
                idle_polls += 1
                if idle_polls == 3:
                    delivered_in_outage.extend(self.delivered)
                    setup.storage.recover()
            return event

    consumer = BlockedConsumer(
        [(0, 1.0), (1, 2.0), setup.next_minute, (0, 3.0), (1, 4.0), (0, 5.0)],
        stop_event,
        setup.clock,
    )
    fa.aggregate_metrics(consumer, aggregator, stop_event)

    assert delivered_in_outage == [1.0, 2.0, 3.0]
    assert setup.storage.values == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert consumer.paused == set()
    assert consumer.committed == {0: 3, 1: 2}


def test_aggregates_go_to_the_configured_bucket(setup: Setup) -> None:
    setup.run([(0, 1.0)])

    assert {bucket for bucket, _ in setup.storage.objects} == {"custom-aggregates"}


def test_waiting_windows_are_retried_only_after_a_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 1000.0
    monkeypatch.setattr(unstored_windows.time, "monotonic", lambda: now)
    attempts = 0

    def store(window: fa.AggregationWindow, deadline: float) -> bool:
        nonlocal attempts
        attempts += 1
        return False

    clock = FakeClock()
    queue = unstored_windows.UnstoredWindows(store)
    queue.append(fa.AggregationWindow(clock(), clock(), {}))

    queue.store_waiting()
    queue.store_waiting()
    assert attempts == 1

    now += unstored_windows.RETRY_INTERVAL_SEC
    queue.store_waiting()
    assert attempts == 2

    queue.store_waiting(force=True)
    assert attempts == 3


def test_an_attempt_starts_no_new_write_after_its_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 1000.0
    monkeypatch.setattr(unstored_windows.time, "monotonic", lambda: now)
    groups = {"a": 1, "b": 2, "c": 3}
    written: list[int] = []

    def slow_write(key: str, group: int) -> None:
        nonlocal now
        now += 15.0
        written.append(group)

    stored = unstored_windows.store_groups(groups, slow_write, deadline=1020.0)

    assert stored == 2
    assert written == [1, 2]
    assert groups == {"c": 3}
