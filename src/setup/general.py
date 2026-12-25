"""The settings that belong to no processor, as far as they have an effect. docs/operations.md lists the others."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from src.algorithms.settings import HIDDEN, Setting, is_secret

if TYPE_CHECKING:
    from collections.abc import Mapping


@dataclass(frozen=True)
class Endings(Setting):
    """A list of file endings."""

    def problem(self, value: object) -> str | None:
        """Say what is wrong with a value, or return None."""
        found = super().problem(value)
        if found or not isinstance(value, list | tuple):
            return found
        if not all(re.fullmatch(r"\.[a-z0-9]{1,10}", str(item)) for item in value):
            return f"{self.name}: endings start with a dot and have small letters and digits, such as .png"
        return None


@dataclass(frozen=True)
class GeneralValue:
    """A setting with its value, and the environment variable that wins over the file."""

    file: str
    name: str
    meaning: str
    value: Any
    variable: str | None
    from_environment: bool
    rule: Setting | None = None


@dataclass(frozen=True)
class General:
    """A setting outside of the processors. The default is what the loader uses when the file leaves it out."""

    file: str
    name: str
    default: Any
    meaning: str
    variable: str | None = None
    rule: Setting | None = None
    former: str | None = None  # what it was called before; a file may still use that

    def read(self, document: Mapping[str, Any], environment: Mapping[str, str]) -> GeneralValue:
        """Take the value from the environment, the file or the default, in this order."""
        override = environment.get(self.variable) if self.variable else None
        name = self.former if self.former and self.former in document and self.name not in document else self.name
        value = override or document.get(name, self.default)
        if is_secret(self.name, value):
            value = HIDDEN
        return GeneralValue(self.file, name, self.meaning, value, self.variable, bool(override), self.rule)


# With a rule a setting can be changed in the dashboard. Connections have none: whoever changes them decides where
# passwords are sent, so this stays with those who can reach the files.
GENERAL = (
    General(
        "pipeline.toml",
        "ingest.endings",
        None,
        "Endings of the files that are processed, unless a processor names its own",
        rule=Endings("ingest.endings", (".jpg", ".png"), ""),
        former="ingest.allowed_image_exts",
    ),
    General(
        "pipeline.toml",
        "ingest.poll_interval_sec",
        None,
        "Seconds between two looks into the folders",
        rule=Setting("ingest.poll_interval_sec", 0.1, "", low=0.01, high=3600),
    ),
    General(
        "pipeline.toml",
        "readiness.stable_window_sec",
        None,
        "Seconds a file must not change before it is used",
        rule=Setting("readiness.stable_window_sec", 0.05, "", low=0, high=3600),
    ),
    General(
        "pipeline.toml",
        "workers.max_workers",
        "auto",
        "Files processed at the same time. auto follows the CPU",
        rule=Setting("workers.max_workers", 2, "", low=1, high=256, words=("auto",)),
    ),
    General(
        "pipeline.toml",
        "workers.commit_batch_size",
        10,
        "Files between two confirmations to Kafka",
        rule=Setting("workers.commit_batch_size", 10, "", low=1, high=10_000),
    ),
    General(
        "flink.toml",
        "windows.tumbling_size_sec",
        60,
        "Seconds that are summed up into one value of a metric",
        rule=Setting("windows.tumbling_size_sec", 60, "", low=1, high=86_400),
    ),
    General(
        "flink.toml",
        "windows.allowed_lateness_sec",
        10,
        "Seconds to wait for late measurements before a value is stored",
        rule=Setting("windows.allowed_lateness_sec", 10, "", low=0, high=3600),
    ),
    General("kafka.toml", "broker.bootstrap_servers", "localhost:9092", "Address of Kafka", "KAFKA_BOOTSTRAP_SERVERS"),
    General("kafka.toml", "security.protocol", "PLAINTEXT", "Encryption and sign-in of Kafka"),
    General("minio.toml", "connection.endpoint", "localhost:9000", "Address of the storage", "MINIO_ENDPOINT"),
    General("minio.toml", "connection.secure", False, "Whether the storage is reached with HTTPS"),  # noqa: FBT003
    General("observability.toml", "metrics.port", 8000, "Port where Prometheus reads the pipeline"),
    General("observability.toml", "tracing.enabled", True, "Whether traces are sent"),  # noqa: FBT003
)
