"""Delivery guarantees of the Python aggregation: what is stored, and which offsets are committed when.

The fake consumer replays a script. It keeps offsets like Kafka does, so a second run after a "crash" starts at the
committed ones.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from unittest.mock import MagicMock

import pytest
from confluent_kafka import KafkaException

import src.app.flink_aggregation as fa
from src.app import unstored_windows
from src.domain.events import EventEnvelope, EventType
from tests.unit.aggregation_fakes import TOPIC, FakeClock, FakeStorage, metric_payload

Step = tuple[int, float] | Callable[[], None] | Exception | None


class FakeConsumer:
    """Implements `MetricConsumer` on a script.

    Steps: `(partition, value)` delivers a metric, `None` is a poll without a message, a function runs between two
    polls, an exception is raised by poll. The stop event is set when the script ends.
    """

    def __init__(self, script: list[Step], stop_event: threading.Event) -> None:
        self._script = list(script)
        self._stop_event = stop_event
        self._next_offset = {0: 0, 1: 0}
        self._current: tuple[int, int] | None = None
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
        partition, value = (0, None) if isinstance(step, Exception) else step
        self._current = (partition, self._next_offset[partition])
        self._next_offset[partition] += 1
        if isinstance(step, Exception):
            raise step
        self.delivered.append(value)
        return EventEnvelope.create(EventType.METRIC_EMITTED, "probe", metric_payload(value))

    def mark_processed(self) -> None:
        assert self._current is not None
        partition, offset = self._current
        self._marked[partition] = offset + 1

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
        self.consumer = FakeConsumer(script, stop_event)
        aggregator = fa.TumblingWindowAggregator(60, self.storage, self.producer, clock=self.clock)
        fa.aggregate_metrics(self.consumer, aggregator, stop_event)

    def next_minute(self) -> None:
        self.clock.advance(60)


@pytest.fixture
def setup(monkeypatch: pytest.MonkeyPatch) -> Setup:
    monkeypatch.setattr(unstored_windows, "RETRY_INTERVAL_SEC", 0.0)
    return Setup()


@pytest.mark.req("AC-AGG-1.3")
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


@pytest.mark.req("AC-AGG-1.2")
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


@pytest.mark.req("AC-AGG-1.1", "AC-AGG-1.2")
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
            # Two windows are stored now, but offset 2 (value 3.0) is marked and not stored yet
            lambda: committed_during_outage.append(dict(setup.consumer.committed)),
            setup.next_minute,
            None,
            lambda: committed_during_outage.append(dict(setup.consumer.committed)),
        ],
    )

    assert setup.storage.values == [1.0, 2.0, 3.0]
    assert committed_during_outage == [{}, {}, {0: 3}]
    starts = sorted(document["window_start"] for document in setup.storage.documents)
    assert starts == ["2026-01-01T12:00:00+00:00", "2026-01-01T12:01:00+00:00", "2026-01-01T12:02:00+00:00"]


@pytest.mark.req("AC-AGG-1.1")
def test_partly_stored_window_continues_with_the_missing_metrics(setup: Setup) -> None:
    aggregator = fa.TumblingWindowAggregator(60, setup.storage, setup.producer, clock=setup.clock)
    aggregator.add_metric(metric_payload(1.0, "a"), "event-1")
    aggregator.add_metric(metric_payload(2.0, "b"), "event-2")
    setup.next_minute()
    setup.storage.writes_until_down = 1

    assert aggregator.flush_ended() is False
    assert setup.storage.values == [1.0]

    setup.storage.recover()
    assert aggregator.flush_ended() is True
    assert setup.storage.values == [1.0, 2.0]
    assert setup.producer.publish_aggregate_produced.call_count == 2


@pytest.mark.req("AC-AGG-1.2")
def test_nothing_is_committed_when_the_last_flush_fails(setup: Setup) -> None:
    setup.storage.down = True

    setup.run([(0, 1.0), None])

    assert setup.consumer.committed == {}
    assert setup.consumer.closed is False  # close() commits the marked messages


@pytest.mark.req("AC-AGG-1.2")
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


def test_undecodable_message_is_skipped(setup: Setup) -> None:
    setup.run([(0, 1.0), ValueError("not JSON"), (0, 2.0)])

    assert setup.storage.values == [1.0, 2.0]
    assert setup.consumer.committed == {0: 3}


def test_failed_announcement_does_not_store_the_window_again(setup: Setup) -> None:
    setup.producer.publish_aggregate_produced.side_effect = BufferError("queue full")

    setup.run([(0, 1.0), setup.next_minute, None, None])

    assert setup.storage.values == [1.0]
    assert setup.producer.publish_aggregate_produced.call_count == 1
    assert setup.consumer.committed == {0: 1}


@pytest.mark.req("AC-AGG-1.1")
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
    )
    fa.aggregate_metrics(consumer, aggregator, stop_event)

    assert delivered_in_outage == [1.0, 2.0, 3.0]
    assert setup.storage.values == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert consumer.paused == set()
    assert consumer.committed == {0: 3, 1: 2}


@pytest.mark.req("AC-STORE-1.2")
def test_aggregates_go_to_the_configured_bucket(setup: Setup) -> None:
    setup.run([(0, 1.0)])

    assert {bucket for bucket, _ in setup.storage.objects} == {"custom-aggregates"}


def test_waiting_windows_are_retried_only_after_a_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 1000.0
    monkeypatch.setattr(unstored_windows.time, "monotonic", lambda: now)
    attempts = 0

    def store(window: fa.ClosedWindow, deadline: float) -> bool:
        nonlocal attempts
        attempts += 1
        return False

    clock = FakeClock()
    queue = unstored_windows.UnstoredWindows(store)
    queue.append(fa.ClosedWindow(clock(), clock(), {}))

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
