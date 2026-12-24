"""Fixtures for integration tests.

Provides test infrastructure:
- Kafka topic management
- MinIO bucket setup
- Test data generation
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

import pytest


@dataclass
class TestConfig:
    """Test configuration from environment."""

    kafka_bootstrap_servers: str
    minio_endpoint: str
    minio_access_key: str
    minio_secret_key: str
    flink_jobmanager: str


@pytest.fixture(scope="session")
def test_config() -> TestConfig:
    """Load test configuration from environment."""
    return TestConfig(
        kafka_bootstrap_servers=os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"),
        minio_endpoint=os.environ.get("MINIO_ENDPOINT", "localhost:9000"),
        minio_access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
        minio_secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin123"),
        flink_jobmanager=os.environ.get("FLINK_JOBMANAGER", "localhost:8081"),
    )


@pytest.fixture(scope="session")
def kafka_available(test_config: TestConfig) -> bool:
    """Check if Kafka is available."""
    try:
        from confluent_kafka.admin import AdminClient

        admin = AdminClient({"bootstrap.servers": test_config.kafka_bootstrap_servers})
        metadata = admin.list_topics(timeout=5)
        return metadata is not None
    except Exception:
        return False


@pytest.fixture(scope="session")
def minio_available(test_config: TestConfig) -> bool:
    """Check if MinIO is available."""
    try:
        from minio import Minio

        client = Minio(
            endpoint=test_config.minio_endpoint,
            access_key=test_config.minio_access_key,
            secret_key=test_config.minio_secret_key,
            secure=False,
        )
        client.list_buckets()
        return True
    except Exception:
        return False


@pytest.fixture
def unique_topic_name() -> str:
    """Generate a unique topic name for test isolation."""
    import uuid

    return f"test-topic-{uuid.uuid4().hex[:8]}"


@pytest.fixture
def unique_bucket_name() -> str:
    """Generate a unique bucket name for test isolation."""
    import uuid

    return f"test-bucket-{uuid.uuid4().hex[:8]}"


@pytest.fixture
def kafka_producer(test_config: TestConfig, kafka_available: bool):
    """Create a Kafka producer for tests."""
    if not kafka_available:
        pytest.skip("Kafka not available")

    from src.streaming.config import load_kafka_config
    from src.streaming.producer import EventProducer

    config = replace(
        load_kafka_config(Path("src/config/kafka.toml")),
        bootstrap_servers=test_config.kafka_bootstrap_servers,
        topic_jobs="test.jobs",
        topic_results="test.results",
        topic_metrics="test.metrics",
        topic_audit_log="test.audit-log",
        topic_aggregates="test.aggregates",
    )

    producer = EventProducer(config)
    yield producer
    producer.close()


@pytest.fixture
def minio_storage(
    test_config: TestConfig, minio_available: bool, unique_bucket_name: str, monkeypatch: pytest.MonkeyPatch
):
    """Create a MinIO storage service for tests."""
    if not minio_available:
        pytest.skip("MinIO not available")

    from src.storage.config import load_minio_config
    from src.storage.minio_service import MinioStorageService

    monkeypatch.setenv("MINIO_ACCESS_KEY", test_config.minio_access_key)
    monkeypatch.setenv("MINIO_SECRET_KEY", test_config.minio_secret_key)
    config = replace(
        load_minio_config(Path("src/config/minio.toml")),
        endpoint=test_config.minio_endpoint,
        secure=False,
        bucket_artifacts=f"{unique_bucket_name}-artifacts",
        bucket_inputs=f"{unique_bucket_name}-inputs",
        bucket_aggregates=f"{unique_bucket_name}-aggregates",
        bucket_metric_values=f"{unique_bucket_name}-metric-values",
        bucket_audit=f"{unique_bucket_name}-audit",
    )

    service = MinioStorageService(config)
    yield service

    # Cleanup buckets after test
    try:
        from minio import Minio

        client = Minio(
            endpoint=test_config.minio_endpoint,
            access_key=test_config.minio_access_key,
            secret_key=test_config.minio_secret_key,
            secure=False,
        )
        for bucket in service.buckets.values():
            try:
                objects = client.list_objects(bucket, recursive=True)
                for obj in objects:
                    client.remove_object(bucket, obj.object_name)
                client.remove_bucket(bucket)
            except Exception:
                pass
    except Exception:
        pass


@pytest.fixture
def sample_image_bytes() -> bytes:
    """Generate sample image-like bytes for testing."""
    # PNG header followed by random data
    png_header = b"\x89PNG\r\n\x1a\n"
    return png_header + os.urandom(1024)


@pytest.fixture
def temp_directory(tmp_path: Path) -> Path:
    """Create a temporary directory for file-based tests."""
    test_dir = tmp_path / "test_input"
    test_dir.mkdir()
    return test_dir
