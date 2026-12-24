"""The SQL job gets the address, the topics, the window and the security settings of the configuration."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest

from src.flink.config import FlinkConfig, load_flink_config
from src.flink.kafka_options import FlinkSettingsError, aggregation_sql, java_client_options
from src.streaming.config import KafkaConfig, load_kafka_config

PLAIN_KEY = "-----BEGIN PRIVATE KEY-----\nMIIabc\n-----END PRIVATE KEY-----\n"
CERTIFICATE = "-----BEGIN CERTIFICATE-----\nMIIdef\n-----END CERTIFICATE-----\n"


@pytest.fixture
def kafka(monkeypatch: pytest.MonkeyPatch) -> KafkaConfig:
    for name in ("KAFKA_BOOTSTRAP_SERVERS", "KAFKA_SASL_USERNAME", "KAFKA_SASL_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    return load_kafka_config(Path("src/config/kafka.toml"))


@pytest.fixture
def flink() -> FlinkConfig:
    return load_flink_config(Path("src/config/flink.toml"))


def signed_in(kafka: KafkaConfig, **values: str) -> KafkaConfig:
    known = {"security_protocol": "SASL_SSL", "sasl_mechanism": "PLAIN", "sasl_username": "ada", "sasl_password": "pw"}
    return replace(kafka, **known | values)


def tables(sql: str) -> list[dict[str, str]]:
    """Return the options of the two tables, read the way SQL does."""
    text = re.sub(r"^--.*$", "", sql, flags=re.MULTILINE)
    return [
        {key: value.replace("''", "'") for key, value in re.findall(r"'([\w.]+)' = '((?:[^']|'')*)'", options)}
        for options in re.findall(r"\) WITH \((.*?)\n\);", text, re.DOTALL)
    ]


class TestSecurity:
    def test_without_security_only_the_protocol_is_said(self, kafka: KafkaConfig) -> None:
        assert java_client_options(kafka) == {"security.protocol": "PLAINTEXT"}

    @pytest.mark.parametrize(
        ("mechanism", "module"),
        [
            ("PLAIN", "org.apache.kafka.common.security.plain.PlainLoginModule"),
            ("SCRAM-SHA-256", "org.apache.kafka.common.security.scram.ScramLoginModule"),
            ("SCRAM-SHA-512", "org.apache.kafka.common.security.scram.ScramLoginModule"),
        ],
    )
    def test_the_sign_in_is_written_the_way_java_reads_it(
        self, kafka: KafkaConfig, mechanism: str, module: str
    ) -> None:
        assert java_client_options(signed_in(kafka, sasl_mechanism=mechanism, sasl_password='a"b\\c')) == {
            "security.protocol": "SASL_SSL",
            "sasl.mechanism": mechanism,
            "sasl.jaas.config": f'{module} required username="ada" password="a\\"b\\\\c";',
        }

    def test_certificates_go_along_with_the_job(self, kafka: KafkaConfig, tmp_path: Path) -> None:
        """The files are on this machine and not on those of the cluster."""
        (tmp_path / "ca.pem").write_text(CERTIFICATE)
        (tmp_path / "client.pem").write_text(CERTIFICATE)
        (tmp_path / "client.key").write_text(PLAIN_KEY)

        assert java_client_options(
            replace(
                kafka,
                security_protocol="SSL",
                ssl_ca_location=str(tmp_path / "ca.pem"),
                ssl_certificate_location=str(tmp_path / "client.pem"),
                ssl_key_location=str(tmp_path / "client.key"),
                ssl_key_password="open",
            )
        ) == {
            "security.protocol": "SSL",
            "ssl.truststore.type": "PEM",
            "ssl.truststore.certificates": CERTIFICATE,
            "ssl.keystore.type": "PEM",
            "ssl.keystore.certificate.chain": CERTIFICATE,
            "ssl.keystore.key": PLAIN_KEY,
            "ssl.key.password": "open",
        }

    @pytest.mark.parametrize(
        ("values", "reason"),
        [
            ({"security_protocol": "TLS"}, "protocol"),
            ({"sasl_mechanism": "GSSAPI"}, "GSSAPI"),
            ({"sasl_mechanism": None}, "sasl_mechanism"),
            ({"sasl_username": None}, "KAFKA_SASL_USERNAME"),
            ({"sasl_password": None}, "KAFKA_SASL_PASSWORD"),
            ({"sasl_password": "hunter2\nx"}, "line break"),
            ({"ssl_ca_location": "/nowhere/ca.pem"}, "ssl_ca_location"),
            ({"ssl_certificate_location": __file__}, "ssl_key_location"),
        ],
    )
    def test_what_cannot_work_is_refused_without_the_password(
        self, kafka: KafkaConfig, values: dict[str, str], reason: str
    ) -> None:
        with pytest.raises(FlinkSettingsError, match=reason) as refused:
            java_client_options(signed_in(kafka, **values))
        assert "hunter2" not in str(refused.value)

    def test_a_key_java_cannot_read_is_refused_with_the_way_out(self, kafka: KafkaConfig, tmp_path: Path) -> None:
        (tmp_path / "c.pem").write_text(CERTIFICATE)
        (tmp_path / "c.key").write_text(PLAIN_KEY.replace("PRIVATE", "RSA PRIVATE"))
        files = {"ssl_certificate_location": str(tmp_path / "c.pem"), "ssl_key_location": str(tmp_path / "c.key")}

        with pytest.raises(FlinkSettingsError, match="openssl pkcs8 -topk8"):
            java_client_options(replace(kafka, security_protocol="SSL", **files))


class TestStatements:
    def test_both_tables_use_address_topics_and_security_of_the_configuration(
        self, kafka: KafkaConfig, flink: FlinkConfig
    ) -> None:
        ours = signed_in(kafka, sasl_password="it's ${topic}; --", topic_metrics="m", topic_aggregates="a")

        source, sink = tables(aggregation_sql(ours, replace(flink, kafka_bootstrap_servers="k1:1,k2:2")))

        assert (source["topic"], sink["topic"]) == ("m", "a")
        for table in (source, sink):
            assert table["properties.bootstrap.servers"] == "k1:1,k2:2"
            assert table["properties.security.protocol"] == "SASL_SSL"
            assert table["properties.sasl.mechanism"] == "PLAIN"
            assert table["properties.sasl.jaas.config"].endswith('password="it\'s ${topic}; --";')

    def test_without_an_address_for_the_cluster_it_is_the_one_everybody_uses(
        self, kafka: KafkaConfig, flink: FlinkConfig
    ) -> None:
        sql = aggregation_sql(
            replace(kafka, bootstrap_servers="broker:9093"), replace(flink, kafka_bootstrap_servers="")
        )

        assert {table["properties.bootstrap.servers"] for table in tables(sql)} == {"broker:9093"}

    @pytest.mark.parametrize(("seconds", "interval"), [(60, "INTERVAL '60' SECOND"), (300, "INTERVAL '300' SECOND(3)")])
    def test_the_window_has_the_configured_length(
        self, kafka: KafkaConfig, flink: FlinkConfig, seconds: int, interval: str
    ) -> None:
        sql = aggregation_sql(kafka, replace(flink, tumbling_size_sec=seconds))

        assert sql.count(f"TUMBLE(event_time, {interval})") == 1
        assert sql.count(f"(event_time, {interval})") == 3

    def test_nothing_is_left_to_be_filled_in(self, kafka: KafkaConfig, flink: FlinkConfig) -> None:
        assert "${" not in aggregation_sql(kafka, flink)

    def test_the_shipped_address_is_the_one_inside_of_the_containers(self, flink: FlinkConfig) -> None:
        assert flink.kafka_bootstrap_servers == "kafka:9093"
