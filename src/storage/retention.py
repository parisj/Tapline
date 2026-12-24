"""How long the storage keeps objects: `[lifecycle]` in minio.toml as lifecycle rules of the buckets.

The storage deletes by itself what is older. Tapline has one rule per bucket, found by its id. Rules of others stay
exactly as they are.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol
from xml.etree import ElementTree as ET

from minio.error import S3Error
from urllib3.exceptions import HTTPError

from src.utils.logging import get_logger

if TYPE_CHECKING:
    from src.storage.config import MinioConfig

logger = get_logger("pipeline.storage.retention")

RULE_ID = "tapline-retention"


class LifecycleStorage(Protocol):
    """What is needed from the storage (see `MinioStorageService`)."""

    @property
    def buckets(self) -> dict[str, str]: ...

    def read_lifecycle(self, bucket: str) -> bytes | None: ...

    def write_lifecycle(self, bucket: str, rules: bytes | None) -> None: ...


def apply_retention(storage: LifecycleStorage, config: MinioConfig) -> None:
    """Make the buckets keep objects as long as the settings say, and log it.

    A storage that refuses keeps everything. That is logged as an error and does not stop the pipeline.

    Raises:
        ValueError: A setting is not a number of days. Nothing was changed.

    """
    settings = {
        "artifacts": ("artifacts_retention_days", config.artifacts_retention_days),
        "inputs": ("inputs_retention_days", config.inputs_retention_days),
        "aggregates": ("aggregates_retention_days", config.aggregates_retention_days),
        "metric-values": ("metric_values_retention_days", config.metric_values_retention_days),
    }
    for name, days in settings.values():
        if type(days) is not int or days < 0:
            msg = f"{name} in minio.toml must be a whole number of days, or 0 to keep everything, not {days!r}"
            raise ValueError(msg)

    for label, (name, days) in settings.items():
        bucket = storage.buckets[label]
        try:
            before = storage.read_lifecycle(bucket)
            after = with_retention(before, days)
            if after != before:
                storage.write_lifecycle(bucket, after)
        except (S3Error, HTTPError, ET.ParseError, ValueError) as error:
            logger.error("The retention of bucket %s is not applied (%s = %d): %s", bucket, name, days, error)  # noqa: TRY400  the message says it all
            continue
        if days:
            logger.warning("Bucket %s: the storage deletes objects older than %d days (%s)", bucket, days, name)
        else:
            logger.info("Bucket %s: Tapline deletes nothing (%s = 0)", bucket, name)


def with_retention(rules: bytes | None, days: int) -> bytes | None:
    """Return lifecycle rules in which only the rule of Tapline is new, changed or gone. None stands for no rules."""
    # An empty document stands for no rules. What is parsed comes from the own storage.
    root = ET.fromstring(rules or b"<LifecycleConfiguration/>")  # noqa: S314  # nosec B314
    namespace = root.tag[: root.tag.index("}") + 1] if root.tag.startswith("{") else ""
    own = [rule for rule in root.findall(f"{namespace}Rule") if rule.findtext(f"{namespace}ID") == RULE_ID]

    if len(own) == bool(days) and all(_days_of(rule, namespace) == days for rule in own):
        return rules
    for rule in own:
        root.remove(rule)
    if days:
        rule = ET.SubElement(root, f"{namespace}Rule")
        ET.SubElement(rule, f"{namespace}ID").text = RULE_ID
        ET.SubElement(rule, f"{namespace}Status").text = "Enabled"
        ET.SubElement(ET.SubElement(rule, f"{namespace}Filter"), f"{namespace}Prefix").text = ""
        ET.SubElement(ET.SubElement(rule, f"{namespace}Expiration"), f"{namespace}Days").text = str(days)
    if len(root) == 0:
        return None
    return ET.tostring(root, default_namespace=namespace[1:-1] or None)


def _days_of(rule: ET.Element, namespace: str) -> int | None:
    """Return after how many days a rule of Tapline deletes, or None if somebody has changed it."""
    days = rule.findtext(f"{namespace}Expiration/{namespace}Days", "")
    is_enabled = rule.findtext(f"{namespace}Status") == "Enabled"
    return int(days) if is_enabled and days.isdecimal() else None
