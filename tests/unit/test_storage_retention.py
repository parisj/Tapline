"""The retention in minio.toml becomes a lifecycle rule, and rules of others stay."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest
from minio.error import S3Error

from src.storage.config import MinioConfig, load_minio_config
from src.storage.retention import RULE_ID, apply_retention, with_retention

FOREIGN = (
    b"<Rule><ID>backup of ops</ID><Status>Enabled</Status><Filter><And><Prefix>x/</Prefix>"
    b"<ObjectSizeGreaterThan>5</ObjectSizeGreaterThan></And></Filter>"
    b"<Expiration><Days>3</Days><ExpiredObjectAllVersions>true</ExpiredObjectAllVersions></Expiration></Rule>"
)


class Buckets:
    """Lifecycle rules in memory."""

    def __init__(self) -> None:
        self.buckets = {name: f"my-{name}" for name in ("artifacts", "inputs", "aggregates", "metric-values")}
        self.rules: dict[str, bytes] = {}
        self.writes: list[str] = []
        self.refused: set[str] = set()

    def read_lifecycle(self, bucket: str) -> bytes | None:
        return self.rules.get(bucket)

    def write_lifecycle(self, bucket: str, rules: bytes | None) -> None:
        if bucket in self.refused:
            raise S3Error(None, "AccessDenied", "denied", bucket, "request", "host")
        self.writes.append(bucket)
        if rules is None:
            del self.rules[bucket]
        else:
            self.rules[bucket] = rules

    def days(self, bucket: str) -> list[str]:
        own = rf"<ID>{RULE_ID}</ID><Status>Enabled</Status>.*?<Expiration><Days>(\d+)</Days></Expiration>"
        return re.findall(own, self.rules.get(bucket, b"").decode())


@pytest.fixture
def config(monkeypatch: pytest.MonkeyPatch) -> MinioConfig:
    monkeypatch.setenv("MINIO_ACCESS_KEY", "k")
    monkeypatch.setenv("MINIO_SECRET_KEY", "s")
    return load_minio_config(Path("src/config/minio.toml"))


def test_the_shipped_settings_delete_nothing(config: MinioConfig) -> None:
    buckets = Buckets()

    apply_retention(buckets, config)

    assert buckets.writes == []


def test_every_setting_becomes_the_rule_of_its_bucket(config: MinioConfig, caplog: pytest.LogCaptureFixture) -> None:
    buckets = Buckets()
    changed = replace(config, inputs_retention_days=7, aggregates_retention_days=90, metric_values_retention_days=30)

    apply_retention(buckets, changed)
    apply_retention(buckets, changed)

    assert {name: buckets.days(name) for name in buckets.buckets.values()} == {
        "my-artifacts": [],
        "my-inputs": ["7"],
        "my-aggregates": ["90"],
        "my-metric-values": ["30"],
    }
    assert len(buckets.writes) == 3, "what is there already is not written again"
    assert "my-aggregates: the storage deletes objects older than 90 days (aggregates_retention_days)" in caplog.text


@pytest.mark.parametrize("days", [0, 5])
def test_rules_of_others_stay_as_they_are(config: MinioConfig, days: int) -> None:
    buckets = Buckets()
    before = b"<LifecycleConfiguration>" + FOREIGN + b"</LifecycleConfiguration>"
    buckets.rules["my-inputs"] = before

    apply_retention(buckets, replace(config, inputs_retention_days=5))
    assert FOREIGN in buckets.rules["my-inputs"]
    assert buckets.days("my-inputs") == ["5"]

    apply_retention(buckets, replace(config, inputs_retention_days=days))
    assert buckets.days("my-inputs") == (["5"] if days else [])
    assert FOREIGN in buckets.rules["my-inputs"]


def test_a_bucket_without_other_rules_ends_up_without_any(config: MinioConfig) -> None:
    buckets = Buckets()

    apply_retention(buckets, replace(config, inputs_retention_days=5))
    apply_retention(buckets, config)

    assert buckets.rules == {}


def test_a_rule_somebody_switched_off_is_put_right() -> None:
    rules = with_retention(None, 5)
    assert rules is not None

    assert with_retention(rules.replace(b"Enabled", b"Disabled"), 5) == rules


def test_rules_in_the_namespace_of_s3_are_understood() -> None:
    space = b' xmlns="http://s3.amazonaws.com/doc/2006-03-01/"'
    rules = with_retention(b"<LifecycleConfiguration" + space + b">" + FOREIGN + b"</LifecycleConfiguration>", 5)

    assert rules is not None
    assert rules.count(b"xmlns") == 1
    assert FOREIGN in rules
    assert with_retention(rules, 5) == rules


@pytest.mark.parametrize("days", [-1, 1.5, "30", True, None])
def test_a_wrong_number_of_days_changes_nothing_at_all(config: MinioConfig, days: object) -> None:
    buckets = Buckets()

    with pytest.raises(ValueError, match="aggregates_retention_days in minio.toml"):
        apply_retention(buckets, replace(config, inputs_retention_days=5, aggregates_retention_days=days))

    assert buckets.writes == []


def test_a_refusal_is_logged_and_the_other_buckets_are_set(
    config: MinioConfig, caplog: pytest.LogCaptureFixture
) -> None:
    buckets = Buckets()
    buckets.refused = {"my-inputs"}

    apply_retention(buckets, replace(config, inputs_retention_days=5, aggregates_retention_days=6))

    assert buckets.days("my-aggregates") == ["6"]
    assert "The retention of bucket my-inputs is not applied" in caplog.text
