"""Fixtures for end-to-end tests.

Provides infrastructure for testing the complete pipeline flow:
- File ingestion -> Kafka -> Worker processing -> MinIO storage
"""

from __future__ import annotations

import os
import struct
import zlib
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from src.storage.config import MinioConfig, load_minio_config
from src.streaming.config import KafkaConfig, load_kafka_config


@dataclass
class E2ETestConfig:
    """E2E test configuration from environment."""

    kafka_bootstrap_servers: str
    minio_endpoint: str
    minio_access_key: str
    minio_secret_key: str


@pytest.fixture(scope="session")
def e2e_config() -> E2ETestConfig:
    """Load E2E test configuration from environment."""
    return E2ETestConfig(
        kafka_bootstrap_servers=os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"),
        minio_endpoint=os.environ.get("MINIO_ENDPOINT", "localhost:9000"),
        minio_access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
        minio_secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin123"),
    )


@pytest.fixture(scope="session")
def infrastructure_available(e2e_config: E2ETestConfig) -> bool:
    """Check if all required infrastructure is available."""
    kafka_ok = False
    minio_ok = False

    # Check Kafka
    try:
        from confluent_kafka.admin import AdminClient

        admin = AdminClient({"bootstrap.servers": e2e_config.kafka_bootstrap_servers})
        metadata = admin.list_topics(timeout=5)
        kafka_ok = metadata is not None
    except Exception:
        pass

    # Check MinIO
    try:
        from minio import Minio

        client = Minio(
            endpoint=e2e_config.minio_endpoint,
            access_key=e2e_config.minio_access_key,
            secret_key=e2e_config.minio_secret_key,
            secure=False,
        )
        client.list_buckets()
        minio_ok = True
    except Exception:
        pass

    return kafka_ok and minio_ok


@pytest.fixture
def skip_without_infrastructure(infrastructure_available: bool) -> None:
    """Skip test if infrastructure is not available."""
    if not infrastructure_available:
        pytest.skip("Required infrastructure (Kafka, MinIO) not available")


def generate_test_png(width: int = 100, height: int = 100, color: tuple = (255, 0, 0)) -> bytes:
    """Generate a valid PNG image for testing."""

    def png_chunk(chunk_type: bytes, data: bytes) -> bytes:
        chunk = chunk_type + data
        return struct.pack(">I", len(data)) + chunk + struct.pack(">I", zlib.crc32(chunk) & 0xFFFFFFFF)

    r, g, b = color

    # IHDR chunk
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)

    # IDAT chunk (compressed image data)
    raw_data = b""
    for _ in range(height):
        raw_data += b"\x00"  # Filter byte (none)
        raw_data += bytes([r, g, b] * width)

    compressed = zlib.compress(raw_data)

    # Build PNG
    png = b"\x89PNG\r\n\x1a\n"
    png += png_chunk(b"IHDR", ihdr_data)
    png += png_chunk(b"IDAT", compressed)
    png += png_chunk(b"IEND", b"")

    return png


@pytest.fixture
def test_image_bytes() -> bytes:
    """Generate a test PNG image."""
    return generate_test_png(width=100, height=100, color=(255, 128, 0))


@pytest.fixture
def test_image_file(tmp_path: Path, test_image_bytes: bytes) -> Path:
    """Create a test image file."""
    image_path = tmp_path / "test_image.png"
    image_path.write_bytes(test_image_bytes)
    return image_path


@pytest.fixture
def kafka_config(e2e_config: E2ETestConfig) -> KafkaConfig:
    """The configuration of the pipeline, for the broker of the tests."""
    return replace(
        load_kafka_config(Path("src/config/kafka.toml")),
        bootstrap_servers=e2e_config.kafka_bootstrap_servers,
        client_id="e2e-test-client",
        consumer_group_id="e2e-test-group",
    )


@pytest.fixture
def minio_config(e2e_config: E2ETestConfig, monkeypatch: pytest.MonkeyPatch) -> MinioConfig:
    """The configuration of the pipeline, for the storage of the tests."""
    monkeypatch.setenv("MINIO_ACCESS_KEY", e2e_config.minio_access_key)
    monkeypatch.setenv("MINIO_SECRET_KEY", e2e_config.minio_secret_key)
    return replace(load_minio_config(Path("src/config/minio.toml")), endpoint=e2e_config.minio_endpoint, secure=False)


@pytest.fixture
def minio_storage(minio_config, skip_without_infrastructure):
    """Create MinioStorageService for E2E tests."""
    from src.storage.minio_service import MinioStorageService

    storage = MinioStorageService(minio_config)
    yield storage


@pytest.fixture
def event_producer(kafka_config, skip_without_infrastructure):
    """Create EventProducer for E2E tests."""
    from src.streaming.producer import EventProducer

    producer = EventProducer(kafka_config)
    yield producer
    producer.close()


@pytest.fixture
def dashboard_available(e2e_config: E2ETestConfig) -> bool:
    """Check if the dashboard API is available."""
    import urllib.request

    try:
        with urllib.request.urlopen("http://localhost:5007/api/health", timeout=2):
            return True
    except Exception:
        return False


@pytest.fixture
def skip_without_dashboard(dashboard_available: bool) -> None:
    """Skip test if dashboard is not available."""
    if not dashboard_available:
        pytest.skip("Dashboard API not available at localhost:5007")
