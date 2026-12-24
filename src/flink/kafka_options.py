"""Writes the settings of Kafka the way Flink needs them.

Flink runs on Java, whose Kafka client names its settings differently from the one of the other processes. What this
returns can contain passwords: do not log it, and do not write it into a file others can read.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.flink.config import FlinkConfig
    from src.streaming.config import KafkaConfig

JOB_NAME = "tapline-metric-aggregation"

_STATEMENTS = Path(__file__).parent / "jobs" / "metric_aggregation.sql"
_PROTOCOLS = ("PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL")
# The names in kafka-clients.jar. In flink-sql-connector-kafka.jar they begin with org.apache.flink.kafka.shaded.
_LOGIN_MODULES = {
    "PLAIN": "org.apache.kafka.common.security.plain.PlainLoginModule",
    "SCRAM-SHA-256": "org.apache.kafka.common.security.scram.ScramLoginModule",
    "SCRAM-SHA-512": "org.apache.kafka.common.security.scram.ScramLoginModule",
}
_KEYS_JAVA_READS = ("-----BEGIN PRIVATE KEY-----", "-----BEGIN ENCRYPTED PRIVATE KEY-----")


class FlinkSettingsError(ValueError):
    """The Flink job cannot use these settings of Kafka. The message contains no password."""


def java_client_options(config: KafkaConfig) -> dict[str, str]:
    """Return the security settings of kafka.toml under the names of the Java client.

    Raises:
        FlinkSettingsError: When something is missing, or cannot be used by the Java client

    """
    protocol = config.security_protocol
    if protocol not in _PROTOCOLS:
        msg = f"protocol in kafka.toml has to be one of {', '.join(_PROTOCOLS)}"
        raise FlinkSettingsError(msg)
    options = {"security.protocol": protocol}
    if protocol.endswith("SSL"):
        options |= _certificates(config)
    if protocol.startswith("SASL"):
        options |= _sign_in(config)
    return options


def _certificates(config: KafkaConfig) -> dict[str, str]:
    """Return the content of the files, because their paths mean nothing on the machines of the cluster."""
    options = {}
    if config.ssl_ca_location:
        options["ssl.truststore.type"] = "PEM"
        options["ssl.truststore.certificates"] = _read("ssl_ca_location", config.ssl_ca_location)
    if config.ssl_certificate_location or config.ssl_key_location:
        if not (config.ssl_certificate_location and config.ssl_key_location):
            msg = "ssl_certificate_location and ssl_key_location in kafka.toml need each other"
            raise FlinkSettingsError(msg)
        key = _read("ssl_key_location", config.ssl_key_location)
        if not any(begin in key for begin in _KEYS_JAVA_READS):
            msg = "Flink reads the key in ssl_key_location only as PKCS #8. Convert it with: openssl pkcs8 -topk8"
            raise FlinkSettingsError(msg)
        options["ssl.keystore.type"] = "PEM"
        options["ssl.keystore.certificate.chain"] = _read("ssl_certificate_location", config.ssl_certificate_location)
        options["ssl.keystore.key"] = key
        if config.ssl_key_password:
            options["ssl.key.password"] = config.ssl_key_password
    return options


def _read(setting: str, path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        msg = f"The file of {setting} in kafka.toml cannot be read as PEM"
        raise FlinkSettingsError(msg) from error


def _sign_in(config: KafkaConfig) -> dict[str, str]:
    mechanism = config.sasl_mechanism or ""
    if mechanism not in _LOGIN_MODULES:
        known = ", ".join(_LOGIN_MODULES)
        msg = f"The Flink job can sign in to Kafka with sasl_mechanism {known}, not with {mechanism or 'none'}"
        raise FlinkSettingsError(msg)
    if not config.sasl_username or not config.sasl_password:
        msg = "Kafka needs a sign-in, but KAFKA_SASL_USERNAME or KAFKA_SASL_PASSWORD is not set"
        raise FlinkSettingsError(msg)
    user, password = _in_quotes(config.sasl_username), _in_quotes(config.sasl_password)
    return {
        "sasl.mechanism": mechanism,
        "sasl.jaas.config": f"{_LOGIN_MODULES[mechanism]} required username={user} password={password};",
    }


def _in_quotes(text: str) -> str:
    """Write a text the way the sign-in settings of Java want it."""
    if not text.isprintable():
        msg = "The user and the password for Kafka must not contain a line break or a control character"
        raise FlinkSettingsError(msg)
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def aggregation_sql(kafka: KafkaConfig, flink: FlinkConfig) -> str:
    """Return the statements of the aggregation job for this configuration.

    Raises:
        FlinkSettingsError: When the job cannot use the settings of Kafka

    """
    security = {f"properties.{name}": value for name, value in java_client_options(kafka).items()}
    values = {
        "job_name": _literal(JOB_NAME),
        "metrics_topic": _literal(kafka.topic_metrics),
        "aggregates_topic": _literal(kafka.topic_aggregates),
        "bootstrap_servers": _literal(kafka_address(kafka, flink)),
        "security": ",\n    ".join(f"{_literal(name)} = {_literal(value)}" for name, value in security.items()),
        "window": _interval(flink.tumbling_size_sec),
    }
    # In one go, so that nothing is filled in inside of a password.
    return re.sub(r"\$\{(\w+)\}", lambda found: values[found[1]], _STATEMENTS.read_text(encoding="utf-8"))


def kafka_address(kafka: KafkaConfig, flink: FlinkConfig) -> str:
    """Return the address of Kafka as the cluster sees it."""
    return flink.kafka_bootstrap_servers or kafka.bootstrap_servers


def _literal(text: str) -> str:
    escaped = text.replace("'", "''")
    return f"'{escaped}'"


def _interval(seconds: int) -> str:
    digits = len(str(seconds))
    # SQL takes two digits, unless it is told that there are more.
    return f"INTERVAL '{seconds}' SECOND" + (f"({digits})" if digits > 2 else "")
