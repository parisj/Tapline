"""From the topic into the stored log, with the broker librdkafka brings along."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import Self

import pytest
from confluent_kafka import Producer

from src.app import audit_recorder
from src.app.audit_recorder import run_audit_recorder
from src.audit.check import LogCheck
from src.audit.log import AuditLog
from src.domain.events import EventEnvelope, EventType
from src.streaming.producer import EventProducer
from tests.unit.kafka_doubles import AssignedConsumer, MockCluster
from tools.demo import DemoStorage

TOPIC = "tapline.audit"


def event(name: str) -> EventEnvelope:
    return EventEnvelope.create(EventType.TASK_CREATED, "inbox", {"task_id": name})


def names(storage: DemoStorage) -> list[str]:
    """The tasks in the stored log, in its order."""
    found = []
    for item in sorted(storage.list_objects("audit", prefix="parts/"), key=lambda item: item["key"]):
        entries = json.loads(storage.retrieve_by_key("audit", item["key"]))["entries"]
        found += [json.loads(entry["content"])["payload"]["task_id"] for entry in entries if entry["kind"] == "event"]
    return found


class Recorder:
    """Runs the recorder in a thread, as the collector process does."""

    def __init__(self, cluster: MockCluster, storage: DemoStorage) -> None:
        self._stop = threading.Event()
        self._thread = threading.Thread(target=run_audit_recorder, args=(cluster.config, storage, self._stop))

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(10)
        assert not self._thread.is_alive()


def wait_for(is_true: Callable[[], bool]) -> None:
    until = time.monotonic() + 15
    while not is_true():
        assert time.monotonic() < until, "this did not happen in time"
        time.sleep(0.05)


@pytest.fixture
def cluster() -> MockCluster:
    return MockCluster()


@pytest.fixture
def storage() -> DemoStorage:
    return DemoStorage(reachable=True)


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audit_recorder, "Consumer", AssignedConsumer)
    monkeypatch.setattr(audit_recorder, "SAVE_SECONDS", 0.1)
    monkeypatch.setattr(audit_recorder, "RETRY_SECONDS", 0.2)


def test_several_producers_at_once_leave_one_valid_chain(cluster: MockCluster, storage: DemoStorage) -> None:
    producers = [EventProducer(cluster.config) for _ in range(3)]

    def publish(producer: EventProducer, thread: int) -> None:
        for i in range(20):
            producer.publish_job_started("inbox", f"{thread}-{i}", "probe", "1.0")

    threads = [threading.Thread(target=publish, args=(producers[n % 3], n)) for n in range(6)]
    with Recorder(cluster, storage):
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for producer in producers:
            producer.close()
        wait_for(lambda: len(names(storage)) >= 120)

    assert sorted(names(storage)) == sorted(f"{thread}-{i}" for thread in range(6) for i in range(20))
    for thread in range(6):  # each in the order it was published
        own = [name for name in names(storage) if name.startswith(f"{thread}-")]
        assert own == [f"{thread}-{i}" for i in range(20)]
    result = LogCheck(storage).run()
    assert (result.status, result.events) == ("valid", 120)


def test_a_restart_goes_on_where_it_stopped_without_gaps_or_repetitions(
    cluster: MockCluster, storage: DemoStorage
) -> None:
    for start in (0, 3, 6):
        for i in range(start, start + 3):
            cluster.put(TOPIC, event(f"t-{i}"))
        with Recorder(cluster, storage):
            wait_for(lambda expected=start + 3: len(names(storage)) >= expected)

    assert names(storage) == [f"t-{i}" for i in range(9)]
    assert LogCheck(storage).run().status == "valid"


def test_events_in_several_partitions_are_all_stored(cluster: MockCluster, storage: DemoStorage) -> None:
    """Before, the producer let Kafka choose, and a topic Kafka creates can have more than one."""
    for i in range(8):
        cluster.put(TOPIC, event(f"t-{i}"), partition=i % 4)
    with Recorder(cluster, storage):
        wait_for(lambda: len(names(storage)) >= 8)
    with Recorder(cluster, storage):
        cluster.put(TOPIC, event("t-8"))
        wait_for(lambda: len(names(storage)) >= 9)

    assert sorted(names(storage)) == [f"t-{i}" for i in range(9)]
    assert LogCheck(storage).run().status == "valid"


def test_while_the_storage_is_away_nothing_is_lost(cluster: MockCluster, storage: DemoStorage) -> None:
    with Recorder(cluster, storage):
        cluster.put(TOPIC, event("t-0"))
        wait_for(lambda: len(names(storage)) == 1)
        storage._reachable = False
        for i in range(1, 5):
            cluster.put(TOPIC, event(f"t-{i}"))
        time.sleep(0.6)
        storage._reachable = True
        wait_for(lambda: len(names(storage)) >= 5)

    assert names(storage) == [f"t-{i}" for i in range(5)]
    assert LogCheck(storage).run().status == "valid"


def test_a_second_recorder_that_wrote_meanwhile_is_noticed(cluster: MockCluster, storage: DemoStorage) -> None:
    with Recorder(cluster, storage):
        cluster.put(TOPIC, event("t-0"))
        wait_for(lambda: len(names(storage)) == 1)
        other = AuditLog.open(storage)
        stored = event("t-1")
        cluster_offset = other.positions[0].offset + 1
        other.add(0, cluster_offset, stored.to_json().encode())
        other.save()
        cluster.put(TOPIC, stored)  # the same event, which this recorder reads now
        cluster.put(TOPIC, event("t-2"))
        wait_for(lambda: len(names(storage)) >= 3)

    assert names(storage) == ["t-0", "t-1", "t-2"]
    assert LogCheck(storage).run().status == "valid"


@pytest.mark.parametrize("count", [1, 2, 5])
def test_a_topic_that_was_created_anew_is_read_from_its_start(storage: DemoStorage, count: int) -> None:
    """Shorter, as long as, and longer than the old one."""
    old = MockCluster()
    for i in range(2):
        old.put(TOPIC, event(f"old-{i}"))
    with Recorder(old, storage):
        wait_for(lambda: len(names(storage)) == 2)

    new = MockCluster()
    for i in range(count):
        new.put(TOPIC, event(f"new-{i}"))
    with Recorder(new, storage):
        wait_for(lambda: len(names(storage)) >= 2 + count)

    assert names(storage) == ["old-0", "old-1", *(f"new-{i}" for i in range(count))]
    assert LogCheck(storage).run().status == "valid"


def test_events_kafka_deleted_before_they_were_stored_are_counted(storage: DemoStorage) -> None:
    """The broker of the tests cannot delete, so the messages are handed over directly."""
    from src.app.audit_recorder import take
    from tests.unit.kafka_doubles import FakeMessage

    log = AuditLog.open(storage)
    for offset in (3, 4, 10):  # the first one may have any position: what was before is not known
        assert take(log, FakeMessage(event(f"t-{offset}").to_json().encode(), topic=TOPIC, offset=offset))
    log.save()

    result = LogCheck(storage).run()
    assert (result.status, result.missing_events, result.events) == ("incomplete", 5, 3)
