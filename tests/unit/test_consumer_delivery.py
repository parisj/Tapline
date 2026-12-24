"""Which offsets EventConsumer commits, and what it does with messages it cannot read."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from confluent_kafka import KafkaError, KafkaException

from src.observability.metrics import KAFKA_CONSUME_ERRORS
from src.streaming.consumer import EventConsumer
from tests.unit.kafka_doubles import (
    AssignedConsumer,
    FakeConsumerClient,
    FakeMessage,
    MockCluster,
    event_consumer,
    handed_out,
    task_created,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


def _message(offset: int, partition: int = 0) -> FakeMessage:
    event = task_created(f"p{partition}-{offset}")
    return FakeMessage(event.to_json().encode(), partition=partition, offset=offset)


def _garbage(offset: int, partition: int = 0) -> FakeMessage:
    return FakeMessage(b"not json", partition=partition, offset=offset)


def _poll_until_event(consumer: EventConsumer) -> str:
    for task_id in handed_out(consumer, polls=50):
        return task_id
    pytest.fail("no event arrived")


class TestAgainstABroker:
    @pytest.fixture
    def cluster(self) -> Iterator[MockCluster]:
        with patch("src.streaming.consumer.Consumer", AssignedConsumer):
            yield MockCluster()

    def test_close_commits_what_was_processed_and_not_what_was_polled(self, cluster: MockCluster) -> None:
        for task_id in ("t-0", "t-1", "t-2"):
            cluster.put("tasks", task_created(task_id))

        with EventConsumer(cluster.config, topics=["tasks"]) as consumer:
            assert _poll_until_event(consumer) == "t-0"
            consumer.mark_processed()
            assert _poll_until_event(consumer) == "t-1"

        assert cluster.committed("tasks") == {0: 1}
        with EventConsumer(cluster.config, topics=["tasks"]) as successor:
            assert _poll_until_event(successor) == "t-1"

    def test_auto_commit_does_not_commit_an_unprocessed_message_either(self, cluster: MockCluster) -> None:
        cluster.put("tasks", task_created("t-0"))

        with EventConsumer(replace(cluster.config, consumer_enable_auto_commit=True), topics=["tasks"]) as consumer:
            assert _poll_until_event(consumer) == "t-0"

        assert cluster.committed("tasks") == {}

    def test_one_commit_covers_every_partition(self, cluster: MockCluster) -> None:
        for partition, count in ((0, 1), (1, 3), (3, 2)):
            for i in range(count):
                cluster.put("tasks", task_created(f"p{partition}-{i}"), partition=partition)

        with EventConsumer(cluster.config, topics=["tasks"]) as consumer:
            for _ in range(6):
                _poll_until_event(consumer)
                consumer.mark_processed()
            consumer.commit_processed()

            assert cluster.committed("tasks") == {0: 1, 1: 3, 3: 2}

    def test_messages_that_cannot_be_decoded_are_skipped_and_counted(self, cluster: MockCluster) -> None:
        errors = KAFKA_CONSUME_ERRORS.labels(topic="tasks", error_type="deserialization_error")
        before = errors._value.get()
        for raw in (b"not json", b"\xff\xfe", b"[]", b'{"event_type": "UNKNOWN"}'):
            cluster.put("tasks", raw)
        cluster.put("tasks", task_created("t-good"))

        with EventConsumer(cluster.config, topics=["tasks"]) as consumer:
            assert _poll_until_event(consumer) == "t-good"
            assert errors._value.get() - before == 4
            consumer.mark_processed()

        assert cluster.committed("tasks") == {0: 5}


class TestSkippedMessages:
    def test_the_log_says_where_the_skipped_message_is(self, caplog: pytest.LogCaptureFixture) -> None:
        consumer = event_consumer(FakeConsumerClient([_garbage(41, partition=2)]))

        assert consumer.poll() is None

        assert "topic=tasks, partition=2, offset=41" in caplog.text

    def test_a_skipped_message_at_the_end_is_not_read_again(self) -> None:
        client = FakeConsumerClient([_message(0), _garbage(1)])
        consumer = event_consumer(client)
        consumer.poll()
        consumer.mark_processed()
        consumer.poll()

        consumer.commit_processed()

        assert client.commits == [{("tasks", 0): 2}]

    def test_a_skipped_message_does_not_commit_the_unprocessed_one_before_it(self) -> None:
        client = FakeConsumerClient([_message(0), _garbage(1)])
        consumer = event_consumer(client)
        consumer.poll()
        consumer.poll()

        consumer.close()

        assert client.commits == []

    def test_a_broker_error_does_not_end_the_consumer(self) -> None:
        timed_out = FakeMessage(error=KafkaError(KafkaError._MAX_POLL_EXCEEDED))
        consumer = event_consumer(FakeConsumerClient([timed_out, _message(0)]))

        assert list(handed_out(consumer, polls=2)) == ["p0-0"]
        assert consumer.stats["errors"] == 1

    def test_a_fatal_error_is_raised(self) -> None:
        fatal = FakeMessage(error=KafkaError(KafkaError._FATAL, "fenced", fatal=True))
        consumer = event_consumer(FakeConsumerClient([fatal]))

        with pytest.raises(KafkaException, match="fenced"):
            consumer.poll()


class TestMarking:
    def test_positions_can_be_marked_later_and_out_of_order(self) -> None:
        client = FakeConsumerClient([_message(0), _message(1), _message(7, partition=1)])
        consumer = event_consumer(client)
        positions = []
        for _ in range(3):
            consumer.poll()
            positions.append(consumer.position)
        consumer.commit_processed()
        assert client.commits == []

        for position in reversed(positions):
            consumer.mark_processed(position)
        consumer.commit_processed()

        assert client.commits == [{("tasks", 0): 2, ("tasks", 1): 8}]

    def test_without_a_message_there_is_nothing_to_mark(self) -> None:
        client = FakeConsumerClient([])
        consumer = event_consumer(client)

        consumer.mark_processed()
        consumer.commit_processed()

        assert consumer.position is None
        assert client.commits == []

    def test_an_offset_is_committed_once(self) -> None:
        client = FakeConsumerClient([_message(0)])
        consumer = event_consumer(client)
        consumer.poll()
        consumer.mark_processed()

        consumer.commit_processed()
        consumer.commit_processed()
        consumer.close()

        assert client.commits == [{("tasks", 0): 1}]


class TestFailedCommit:
    def test_a_failed_commit_is_raised_and_can_be_repeated(self) -> None:
        client = FakeConsumerClient([_message(0)])
        consumer = event_consumer(client)
        consumer.poll()
        consumer.mark_processed()
        client.refuse_commits = True
        with pytest.raises(KafkaException):
            consumer.commit_processed()

        client.refuse_commits = False
        consumer.commit_processed()

        assert client.commits == [{("tasks", 0): 1}]

    def test_a_partition_the_broker_refused_is_committed_the_next_time(self) -> None:
        client = FakeConsumerClient([_message(0), _message(0, partition=1)])
        consumer = event_consumer(client)
        for _ in range(2):
            consumer.poll()
            consumer.mark_processed()
        client.refused_partitions = {1}
        with pytest.raises(KafkaException):
            consumer.commit_processed()

        client.refused_partitions = set()
        consumer.commit_processed()

        assert client.commits == [{("tasks", 0): 1}, {("tasks", 1): 1}]

    def test_a_commit_does_not_block_while_the_broker_is_away(self) -> None:
        """Without a broker, the commit of librdkafka returns after 30 seconds, or not at all."""
        client = FakeConsumerClient([_message(0)])
        consumer = event_consumer(client)
        consumer.poll()
        consumer.mark_processed()
        client.away = True

        with pytest.raises(KafkaException):
            consumer.commit_processed()
        consumer.close()

        assert client.commits == []
        assert client.coordinator_checks == 2

    def test_close_tries_a_failing_commit_once(self) -> None:
        """A commit from the revoke callback during close can abort the process inside librdkafka."""
        client = FakeConsumerClient([_message(0)])
        consumer = event_consumer(client)
        consumer.poll()
        consumer.mark_processed()
        client.refuse_commits = True

        consumer.close()

        assert client.commit_attempts == 1
        with pytest.raises(RuntimeError, match="closed"):
            consumer.poll()


class TestRebalance:
    def test_a_revoked_partition_is_committed_and_then_forgotten(self) -> None:
        client = FakeConsumerClient([_message(0), _message(0, partition=1), lambda: client.revoke(0)])
        consumer = event_consumer(client)
        for _ in range(2):
            consumer.poll()
            consumer.mark_processed()

        consumer.poll()
        assert client.commits == [{("tasks", 0): 1}]

        consumer.close()
        assert client.commits == [{("tasks", 0): 1}, {("tasks", 1): 1}]

    def test_an_unprocessed_message_of_a_revoked_partition_is_left_to_the_next_owner(self) -> None:
        client = FakeConsumerClient([_message(0), lambda: client.revoke(0)])
        consumer = event_consumer(client)
        consumer.poll()
        consumer.poll()

        consumer.mark_processed()
        consumer.close()

        assert client.commits == []

    def test_buffered_work_is_stored_before_its_offsets_are_committed(self) -> None:
        """The aggregation marks a measurement when its window is stored, at the latest when the partition moves."""
        client = FakeConsumerClient([_message(0), lambda: client.revoke(0)])
        consumer = event_consumer(client, before_revoke=EventConsumer.mark_processed)
        consumer.poll()

        consumer.poll()

        assert client.commits == [{("tasks", 0): 1}]

    def test_a_lost_partition_is_not_committed(self) -> None:
        client = FakeConsumerClient([_message(0), lambda: client.lose(0)])
        consumer = event_consumer(client)
        consumer.poll()
        consumer.mark_processed()

        consumer.poll()
        consumer.close()

        assert client.commits == []

    def test_a_failed_commit_does_not_break_the_rebalance(self) -> None:
        client = FakeConsumerClient([_message(0), lambda: client.revoke(0), _message(5, partition=1)])
        client.refuse_commits = True
        consumer = event_consumer(client)
        consumer.poll()
        consumer.mark_processed()

        assert list(handed_out(consumer, polls=2)) == ["p1-5"]


class TestHold:
    """A caller that is busy calls ``hold`` again and again, so that Kafka does not take its partitions away."""

    def test_all_partitions_are_paused_until_the_next_poll(self) -> None:
        client = FakeConsumerClient([_message(0)])
        consumer = event_consumer(client)
        consumer.poll()

        consumer.hold()
        assert client.paused == {0, 1, 2, 3}

        consumer.poll()
        assert client.paused == set()

    def test_a_message_that_comes_anyway_is_handed_out_by_the_next_polls_in_order(self) -> None:
        """From a partition that was assigned a moment ago and is not paused yet."""
        client = FakeConsumerClient([_message(0), _message(3, partition=1), _message(4, partition=1), _message(1)])
        consumer = event_consumer(client)
        consumer.poll()

        consumer.hold()
        consumer.hold()
        consumer.mark_processed()
        assert consumer.stats["consumed"] == 1

        assert list(handed_out(consumer, polls=3)) == ["p1-3", "p1-4", "p0-1"]
        consumer.commit_processed()
        assert client.commits == [{("tasks", 0): 1}]

    def test_a_partition_that_arrives_meanwhile_is_paused_too(self) -> None:
        client = FakeConsumerClient([_message(0)])
        client.assigned = {0}
        consumer = event_consumer(client)
        consumer.poll()
        consumer.hold()

        client.gain(2)
        consumer.hold()

        assert client.paused == {0, 2}

    def test_a_partition_that_goes_takes_its_waiting_message_along_and_is_not_left_paused(self) -> None:
        """Otherwise it would stay silent when it comes back."""
        client = FakeConsumerClient([_message(0), _message(7, partition=1), lambda: client.revoke(1)])
        consumer = event_consumer(client)
        consumer.poll()

        for _ in range(3):
            consumer.hold()
        assert client.paused == {0, 2, 3}

        assert list(handed_out(consumer, polls=2)) == []

    def test_what_the_caller_paused_stays_paused(self) -> None:
        client = FakeConsumerClient([])
        consumer = event_consumer(client)
        consumer.poll()
        consumer.pause_partition("tasks", 3)

        consumer.hold()
        consumer.poll()

        assert client.paused == {3}

    def test_it_can_be_asked_whether_the_partition_is_still_there(self) -> None:
        client = FakeConsumerClient([_message(0), _message(5, partition=1), lambda: client.lose(1)])
        consumer = event_consumer(client)
        consumer.poll()
        assert consumer.is_current_ours
        consumer.poll()
        assert consumer.is_current_ours

        consumer.hold()

        assert not consumer.is_current_ours
