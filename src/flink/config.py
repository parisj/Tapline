"""Loads flink.toml: how measurements are summed up."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from src.config.base import get_section, load_toml

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class FlinkConfig:
    """The windows are for both aggregations, the address of Kafka is only for a Flink cluster."""

    tumbling_size_sec: int = 60
    allowed_lateness_sec: int = 10
    kafka_consumer_group: str = "tapline-flink"
    kafka_bootstrap_servers: str = ""  # Empty means the address in kafka.toml.


def load_flink_config(path: Path) -> FlinkConfig:
    """Read the file. What it does not say has its default, and what earlier versions had in it is ignored."""
    doc = load_toml(path)
    windows = get_section(doc, "windows")
    kafka = get_section(doc, "kafka")
    default = FlinkConfig()
    return FlinkConfig(
        tumbling_size_sec=windows.get("tumbling_size_sec", default.tumbling_size_sec),
        allowed_lateness_sec=windows.get("allowed_lateness_sec", default.allowed_lateness_sec),
        kafka_consumer_group=kafka.get("consumer_group", default.kafka_consumer_group),
        kafka_bootstrap_servers=kafka.get("bootstrap_servers", default.kafka_bootstrap_servers),
    )
