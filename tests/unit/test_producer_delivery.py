"""What EventProducer knows about the delivery of the events it was given."""

from __future__ import annotations

import threading

import pytest

from src.streaming import producer as producer_module
from src.streaming.producer import DeliveryError, EventProducer
from tests.unit.kafka_doubles import FakeProducerClient, event_producer


def _start(producer: EventProducer, task_id: str = "t-1") -> None:
    producer.publish_job_started("inbox", task_id, "probe", "1.0")


class TestTrackDeliveries:
    def test_a_batch_is_delivered_once_every_message_is_acknowledged(self) -> None:
        client = FakeProducerClient()
        producer = event_producer(client)

        with producer.track_deliveries() as batch:
            _start(producer)

        assert producer.wait_delivered(batch, timeout=1.0) is True
        assert [topic for topic, _ in client.delivered] == ["tapline.tasks", "tapline.audit"]

    def test_messages_without_an_answer_are_not_delivered(self) -> None:
        client = FakeProducerClient()
        client.stalled = True
        producer = event_producer(client)
        with producer.track_deliveries() as batch:
            _start(producer)

        assert producer.wait_delivered(batch, timeout=0.02) is False

        client.stalled = False
        assert producer.wait_delivered(batch, timeout=1.0) is True

    @pytest.mark.parametrize("topic", ["tapline.tasks", "tapline.audit"])
    def test_a_failed_delivery_raises(self, topic: str) -> None:
        client = FakeProducerClient()
        client.failing_topics = {topic}
        producer = event_producer(client)
        with producer.track_deliveries() as batch:
            _start(producer)

        with pytest.raises(DeliveryError, match="_MSG_TIMED_OUT"):
            producer.wait_delivered(batch, timeout=1.0)

    def test_a_failure_elsewhere_does_not_concern_the_batch(self) -> None:
        client = FakeProducerClient()
        client.failing_topics = {"tapline.metrics"}
        producer = event_producer(client)

        def publish_from_another_worker() -> None:
            producer.publish_metric_emitted("inbox", "t-2", "probe", "1.0", "sharpness", 1.0, 1)

        with producer.track_deliveries() as batch:
            other = threading.Thread(target=publish_from_another_worker)
            other.start()
            other.join()
            _start(producer)

        assert producer.wait_delivered(batch, timeout=1.0) is True
        assert producer.delivery_stats == (2, 1)


class TestFullQueue:
    def test_publishing_waits_for_room(self) -> None:
        client = FakeProducerClient(capacity=1)
        producer = event_producer(client)

        for i in range(5):
            _start(producer, f"t-{i}")
        producer.flush()

        tasks = [event["payload"]["task_id"] for topic, event in client.delivered if topic == "tapline.tasks"]
        assert tasks == ["t-0", "t-1", "t-2", "t-3", "t-4"]
        assert len(client.delivered) == 10

    def test_a_queue_that_never_drains_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(producer_module, "_QUEUE_FULL_TIMEOUT_SEC", 0.02)
        client = FakeProducerClient(capacity=0)

        with pytest.raises(BufferError):
            _start(event_producer(client))
