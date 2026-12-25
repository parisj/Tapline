"""Tapline pipeline entry point.

Streaming mode pipeline using Kafka/Flink/MinIO architecture.
"""

from __future__ import annotations

import atexit
import os
import threading
import time
from pathlib import Path

import cv2
from confluent_kafka import KafkaException
from dotenv import load_dotenv

from src.access.store import data_directory
from src.algorithms.registry import build_default_registry
from src.app.signals import install_signal_handlers, limit_stop_time
from src.clients.config import load_clients
from src.clients.fetch import ClientFetcher
from src.config.loader import RuntimeConfig, load_runtime_config
from src.dispatch.dispatcher import Dispatcher
from src.dispatch.endings import endings_by_folder
from src.dispatch.routes import RoutesConfigError, build_dispatch_plans, load_routes_toml
from src.ingest.kafka_observer import KafkaDirectoryObserver
from src.ingest.memory import FILE as MEMORY_FILE
from src.ingest.memory import IngestMemory
from src.observability.config import ObservabilityConfig, load_observability_config
from src.observability.metrics import (
    PIPELINE_UP,
    WORKER_POOL_SIZE,
    configure_metrics,
    set_build_info,
    set_config_info,
)
from src.observability.tracing import configure_tracing, shutdown_tracing
from src.setup.review import SetupError, fingerprint, require_valid
from src.storage.config import load_minio_config
from src.storage.minio_service import MinioStorageService
from src.storage.retention import apply_retention
from src.streaming.config import load_kafka_config
from src.streaming.producer import EventProducer
from src.streaming.topics import create_missing_topics
from src.utils.logging import configure_logging, get_logger
from src.workers.kafka_pool import KafkaWorkerPool

logger = get_logger("pipeline.app.main")

# How long a stop waits for the search for files, so that it can remember what it has published
_OBSERVER_STOP_TIMEOUT_SEC = 6.0
_KAFKA_RETRY_SEC = 2.0

# Version
__version__ = "0.1.0"


def build_app(
    cfg: RuntimeConfig,
) -> tuple[KafkaDirectoryObserver, KafkaWorkerPool, EventProducer, MinioStorageService]:
    """Build streaming Kafka/Flink/MinIO-based pipeline components."""
    kafka_config = load_kafka_config(Path("src/config/kafka.toml"))
    minio_config = load_minio_config(Path("src/config/minio.toml"))

    storage = MinioStorageService(minio_config)
    apply_retention(storage, minio_config)
    producer = EventProducer(kafka_config)

    registry = build_default_registry()

    try:
        loaded_routes = load_routes_toml(
            Path("src/config/routes.toml"),
            config_root=Path("src/config"),
        )
    except RoutesConfigError as e:
        logger.exception("Failed to load routes.toml: %s", e)
        raise

    plans = build_dispatch_plans(loaded_routes, registry=registry)
    dispatcher = Dispatcher(routes=plans)

    observer = KafkaDirectoryObserver(
        directories=cfg.directories,
        producer=producer,
        memory=IngestMemory(data_directory() / MEMORY_FILE),
        poll_interval_sec=cfg.ingest_poll_interval_sec,
        endings=endings_by_folder(loaded_routes, plans, cfg.endings),
        stable_window_sec=cfg.readiness_stable_window_sec,
    )

    worker_pool = KafkaWorkerPool(
        kafka_config=kafka_config,
        dispatcher=dispatcher,
        storage=storage,
        producer=producer,
        directories=cfg.directories,
        max_workers=cfg.workers_max,
        commit_batch_size=cfg.commit_batch_size,
        io_workers=cfg.io_workers,
        artifact_upload_workers=cfg.artifact_upload_workers,
    )

    return observer, worker_pool, producer, storage


def _share_cores(workers: int) -> None:
    """Give every worker its part of the cores.

    OpenCV starts a thread for each core whenever it is called. With several workers these get in each other's way,
    which takes a quarter more processor time for the same images.
    """
    cv2.setNumThreads(max(1, (os.cpu_count() or 1) // workers))


def _topics_are_there(workers: int, stop: threading.Event) -> bool:
    """Wait for Kafka and create what is missing. Returns False if the pipeline is stopped before Kafka answers.

    Nothing may be published earlier, because that would create a topic with the default number of partitions.
    """
    config = load_kafka_config(Path("src/config/kafka.toml"))
    is_reported = False
    while not stop.is_set():
        try:
            create_missing_topics(config, workers)
        except KafkaException as error:
            if not is_reported:
                logger.warning("Kafka does not answer at %s, waiting for it: %s", config.bootstrap_servers, error)
                is_reported = True
            stop.wait(_KAFKA_RETRY_SEC)
        else:
            return True
    return False


def run(cfg: RuntimeConfig, obs_config: ObservabilityConfig) -> None:
    """Run the streaming pipeline (ingest + workers).

    For full pipeline with aggregation, use pipeline_runner.py.

    Raises:
        WorkerDiedError: A worker thread died. Everything is shut down first, so the process ends with an error.

    """
    observer, worker_pool, producer, _storage = build_app(cfg=cfg)
    fetcher = ClientFetcher(
        load_clients(Path("src/config/clients.toml")),
        cfg.directories,
        observer.endings,
        data_directory(),
    )

    stop = threading.Event()
    install_signal_handlers(stop)

    try:
        PIPELINE_UP.set(1)
        WORKER_POOL_SIZE.set(cfg.workers_max)
        _share_cores(cfg.workers_max)

        if _topics_are_there(cfg.workers_max, stop):
            worker_pool.start()
            time.sleep(0.5)  # Allow consumer group stabilization
            fetcher.start()
            observer.start()
            logger.info("Pipeline started. Ctrl+C to stop.")

        logger.info(
            "Workers: %d, Directories: %d",
            cfg.workers_max,
            len(cfg.directories),
        )
        logger.info(
            "Observability: tracing=%s, metrics=%s",
            obs_config.tracing_enabled,
            obs_config.metrics_enabled,
        )

        while not stop.is_set():
            time.sleep(1.0)
            producer.poll(0)
            worker_pool.raise_if_worker_died()
            observer.raise_if_died()
    finally:
        logger.info("Stopping pipeline...")
        limit_stop_time()  # also after an error, when no signal has done it
        PIPELINE_UP.set(0)
        fetcher.stop()
        observer.stop()
        worker_pool.stop()
        if not observer.join(_OBSERVER_STOP_TIMEOUT_SEC):
            logger.warning("The search for files did not stop in time; its last files are published again")
        producer.close()

    # A worker can also die while it finishes its last task
    worker_pool.raise_if_worker_died()
    logger.info("Pipeline stopped.")


def main() -> None:
    """Main entry point."""
    load_dotenv()

    obs_config = load_observability_config(Path("src/config/observability.toml"))
    configure_logging(obs_config)

    logger.info("Tapline starting...")

    configure_tracing(obs_config)
    atexit.register(shutdown_tracing)

    metrics_started = configure_metrics(obs_config)
    if metrics_started:
        logger.info("Metrics server started on port %d", obs_config.metrics_port)

    set_build_info(version=__version__, mode="streaming")

    config_root = Path("src/config")
    try:
        require_valid(config_root)
    except SetupError as error:
        logger.error("%s", error)  # noqa: TRY400  the message says what to fix, a stack trace would hide it
        raise SystemExit(1) from error
    set_config_info(fingerprint(config_root))

    cfg = load_runtime_config(Path("src/config/pipeline.toml"))
    run(cfg, obs_config)


if __name__ == "__main__":
    main()
