"""Every Kafka consumer of the pipeline connects with the configured security settings."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

import src.streaming.consumer as streaming_consumer
from src.app import aggregate_consumer, metric_values_collector
from src.streaming.config import KafkaConfig, load_kafka_config
from src.streaming.consumer import BatchEventConsumer, EventConsumer


@pytest.mark.parametrize(
    ("module", "create"),
    [
        (streaming_consumer, lambda config: EventConsumer(config, ["topic"])),
        (streaming_consumer, lambda config: BatchEventConsumer(config, ["topic"])),
        (aggregate_consumer, lambda config: aggregate_consumer._create_consumer(config, "group", "topic")),
        (
            metric_values_collector,
            lambda config: metric_values_collector._create_consumer(config, "group", "topic", MagicMock()),
        ),
    ],
    ids=["EventConsumer", "BatchEventConsumer", "aggregate_consumer", "metric_values_collector"],
)
def test_consumer_uses_tls_and_sasl(
    module: Any,
    create: Callable[[KafkaConfig], object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = MagicMock()
    monkeypatch.setattr(module, "Consumer", client)
    config = replace(
        load_kafka_config(Path("src/config/kafka.toml")),
        security_protocol="SASL_SSL",
        ssl_ca_location="/etc/ca.pem",
        sasl_mechanism="SCRAM-SHA-256",
        sasl_username="user",
        sasl_password="x" * 8,
    )

    create(config)

    settings = client.call_args.args[0]
    assert settings["security.protocol"] == "SASL_SSL"
    assert settings["ssl.ca.location"] == "/etc/ca.pem"
    assert settings["sasl.mechanism"] == "SCRAM-SHA-256"
    assert settings["sasl.username"] == "user"
    assert settings["sasl.password"] == "x" * 8
