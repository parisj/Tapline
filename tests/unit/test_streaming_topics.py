"""Topics exist with the configured partitions before anything is written to them."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

from confluent_kafka import KafkaError, KafkaException

from src.streaming.topics import create_missing_topics
from tests.unit.kafka_doubles import kafka_config

if TYPE_CHECKING:
    import pytest


class FakeAdmin:
    """A broker with some topics. The mock cluster of librdkafka cannot create any."""

    def __init__(self, topics: dict[str, int], refused: dict[str, int] | None = None) -> None:
        self.topics = topics
        self.refused = refused or {}
        self.created: dict[str, int] = {}

    def list_topics(self, timeout: float) -> Any:
        return SimpleNamespace(
            topics={name: SimpleNamespace(partitions=dict.fromkeys(range(n))) for name, n in self.topics.items()}
        )

    def create_topics(self, topics: list[Any], **_: Any) -> dict[str, Any]:
        return {topic.topic: SimpleNamespace(result=lambda t=topic: self._create(t)) for topic in topics}

    def _create(self, topic: Any) -> None:
        if topic.topic in self.refused:
            raise KafkaException(KafkaError(self.refused[topic.topic], "refused"))
        self.created[topic.topic] = topic.num_partitions


CONFIG = replace(kafka_config(), jobs_partitions=6, results_partitions=5, metrics_partitions=4, aggregates_partitions=3)


def _create(admin: FakeAdmin, workers: int = 4) -> None:
    with patch("src.streaming.topics.AdminClient", return_value=admin):
        create_missing_topics(CONFIG, workers)


def test_all_topics_get_their_configured_partitions() -> None:
    admin = FakeAdmin({})

    _create(admin)

    assert admin.created == {
        "tapline.tasks": 6,
        "tapline.results": 5,
        "tapline.metrics": 4,
        "tapline.audit": 1,
        "tapline.aggregates": 3,
    }


def test_a_topic_that_exists_is_not_changed_and_said_to_be_too_small(caplog: pytest.LogCaptureFixture) -> None:
    admin = FakeAdmin({"tapline.tasks": 2, "tapline.audit": 1})

    _create(admin, workers=8)

    assert not {"tapline.tasks", "tapline.audit"} & admin.created.keys()
    [warning] = [record.getMessage() for record in caplog.records if record.levelname == "WARNING"]
    assert "tapline.tasks has 2 partitions" in warning
    assert "8 workers" in warning


def test_a_new_topic_with_fewer_partitions_than_workers_is_mentioned_too(caplog: pytest.LogCaptureFixture) -> None:
    _create(FakeAdmin({}), workers=7)

    assert "tapline.tasks has 6 partitions" in caplog.text


def test_enough_partitions_are_not_mentioned(caplog: pytest.LogCaptureFixture) -> None:
    _create(FakeAdmin({"tapline.tasks": 4}), workers=4)

    assert [record for record in caplog.records if record.levelname == "WARNING"] == []


def test_another_process_may_be_faster(caplog: pytest.LogCaptureFixture) -> None:
    _create(FakeAdmin({}, refused={"tapline.metrics": KafkaError.TOPIC_ALREADY_EXISTS}))

    assert [record for record in caplog.records if record.levelname == "ERROR"] == []


def test_a_topic_that_may_not_be_created_is_said_and_the_others_are_created(caplog: pytest.LogCaptureFixture) -> None:
    admin = FakeAdmin({}, refused={"tapline.metrics": KafkaError.TOPIC_AUTHORIZATION_FAILED})

    _create(admin)

    assert "tapline.metrics" in caplog.text
    assert len(admin.created) == 4
