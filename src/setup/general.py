"""The settings that belong to no processor, as far as they have an effect. docs/operations.md lists the others."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping


@dataclass(frozen=True)
class GeneralValue:
    """A setting with its value, and the environment variable that wins over the file."""

    file: str
    name: str
    meaning: str
    value: Any
    variable: str | None
    from_environment: bool


@dataclass(frozen=True)
class General:
    """A setting outside of the processors. The default is what the loader uses when the file leaves it out."""

    file: str
    name: str
    default: Any
    meaning: str
    variable: str | None = None

    def read(self, document: Mapping[str, Any], environment: Mapping[str, str]) -> GeneralValue:
        """Take the value from the environment, the file or the default, in this order."""
        override = environment.get(self.variable) if self.variable else None
        value = override or document.get(self.name, self.default)
        return GeneralValue(self.file, self.name, self.meaning, value, self.variable, bool(override))


GENERAL = (
    General("pipeline.toml", "ingest.allowed_image_exts", None, "Endings of the files that are processed"),
    General("pipeline.toml", "ingest.poll_interval_sec", None, "Seconds between two looks into the folders"),
    General("pipeline.toml", "readiness.stable_window_sec", None, "Seconds a file must not change before it is used"),
    General("pipeline.toml", "readiness.max_wait_sec", None, "Seconds to wait for that. Then the file is tried later"),
    General("pipeline.toml", "workers.max_workers", "auto", "Files processed at the same time. auto follows the CPU"),
    General("pipeline.toml", "workers.commit_batch_size", 10, "Files between two confirmations to Kafka"),
    General("flink.toml", "windows.tumbling_size_sec", 60, "Seconds that are summed up into one value of a metric"),
    General("kafka.toml", "broker.bootstrap_servers", "localhost:9092", "Address of Kafka", "KAFKA_BOOTSTRAP_SERVERS"),
    General("kafka.toml", "security.protocol", "PLAINTEXT", "Encryption and sign-in of Kafka"),
    General("minio.toml", "connection.endpoint", "localhost:9000", "Address of the storage", "MINIO_ENDPOINT"),
    General("minio.toml", "connection.secure", False, "Whether the storage is reached with HTTPS"),  # noqa: FBT003
    General("observability.toml", "metrics.port", 8000, "Port where Prometheus reads the pipeline"),
    General("observability.toml", "tracing.enabled", True, "Whether traces are sent"),  # noqa: FBT003
)
