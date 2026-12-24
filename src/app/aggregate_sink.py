"""Aggregate sink entry point.

When using Flink SQL mode:
- Consumes raw aggregate records from Kafka (produced by Flink SQL)
- Writes them to MinIO for dashboard access

When using Python aggregation mode (default):
- Python aggregation writes directly to MinIO, so no Kafka consumption needed
- Only runs the metric values collector

Also runs a metric values collector that stores raw metric values
for AnalysisKind-specific computations (histograms, ellipses, etc.), and the
recorder that stores the history of the task and result events.

Usage:
    pixi run aggregate-sink

This should be run alongside:
    - pixi run run (main pipeline)
    - pixi run pipeline (includes Python aggregation by default)

Set TAPLINE_USE_FLINK_SQL=true to use Flink SQL mode.
"""

from __future__ import annotations

import atexit
import os
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import load_dotenv

if TYPE_CHECKING:
    from collections.abc import Callable

from src.app.audit_recorder import run_audit_recorder
from src.app.metric_values_collector import run_metric_values_collector
from src.app.signals import install_signal_handlers
from src.flink.config import load_flink_config
from src.observability.config import load_observability_config
from src.observability.tracing import configure_tracing, shutdown_tracing
from src.storage.config import load_minio_config
from src.storage.minio_service import MinioStorageService
from src.streaming.config import load_kafka_config
from src.utils.logging import configure_logging, get_logger

logger = get_logger("pipeline.app.aggregate_sink")

# Time for the collector to store and commit its last window, and for the recorder to store its last events. Shorter
# than STOP_TIMEOUT_SEC in `src/app/signals.py`.
_COLLECTOR_STOP_TIMEOUT_SEC = 25.0


class _Supervisor:
    """Runs a part of the process in a thread, and stops the process when that part ends by itself."""

    def __init__(self, name: str, run: Callable[[], None], stop_event: threading.Event) -> None:
        self._name = name
        self._run = run
        self._stop_event = stop_event
        self._thread = threading.Thread(target=self._supervise, name=name, daemon=True)
        self._failed = False

    def start(self) -> None:
        self._thread.start()
        logger.info("Started in the background: %s", self._name)

    def has_ended_well(self, timeout: float) -> bool:
        """Wait for the end after the process was asked to stop."""
        self._thread.join(timeout=timeout)
        if self._thread.is_alive():
            logger.error(
                "Not stopped in time: %s. What it did not store is read again after the next start", self._name
            )
            return False
        return not self._failed

    def _supervise(self) -> None:
        try:
            self._run()
        except Exception:
            # Nobody sees an exception that leaves a thread, so it is recorded here for the main thread.
            logger.exception("Failed: %s", self._name)
            self._failed = True
        finally:
            if not self._stop_event.is_set():
                logger.error("Ended without being asked to, stopping the process: %s", self._name)
                self._failed = True
                self._stop_event.set()


def main() -> None:
    """Main entry point for aggregate sink."""
    load_dotenv()

    # Check if using Flink SQL mode
    use_flink_sql = os.environ.get("TAPLINE_USE_FLINK_SQL", "").lower() == "true"

    # Load configs
    obs_config = load_observability_config(Path("src/config/observability.toml"))
    flink_config = load_flink_config(Path("src/config/flink.toml"))
    kafka_config = load_kafka_config(Path("src/config/kafka.toml"))
    minio_config = load_minio_config(Path("src/config/minio.toml"))

    # Configure logging and tracing
    configure_logging(obs_config)
    configure_tracing(obs_config)
    atexit.register(shutdown_tracing)

    mode = "Flink SQL" if use_flink_sql else "Python aggregation"
    logger.info("Aggregate sink starting (mode: %s)...", mode)

    # Initialize storage
    storage = MinioStorageService(minio_config)

    # Setup stop event and signal handlers
    stop_event = threading.Event()
    install_signal_handlers(stop_event)

    parts = [
        _Supervisor(
            "metric-values-collector",
            lambda: run_metric_values_collector(flink_config, kafka_config, storage, stop_event),
            stop_event,
        ),
        _Supervisor("audit-recorder", lambda: run_audit_recorder(kafka_config, storage, stop_event), stop_event),
    ]
    for part in parts:
        part.start()

    if use_flink_sql:
        # Flink SQL mode: consume from tapline.aggregates topic
        from src.app.aggregate_consumer import run_aggregate_consumer

        logger.info("Running Flink SQL aggregate consumer (tapline.aggregates topic)")
        run_aggregate_consumer(flink_config, kafka_config, storage, stop_event)
    else:
        # Python aggregation mode: aggregates written directly to MinIO
        # Just keep the values collector running
        logger.info(
            "Python aggregation mode: aggregates written directly to MinIO by flink_aggregation.py",
        )
        logger.info("Running metric values collector only...")

        # Wait for stop signal
        while not stop_event.is_set():
            stop_event.wait(timeout=1.0)

    deadline = time.monotonic() + _COLLECTOR_STOP_TIMEOUT_SEC
    ended_well = [part.has_ended_well(max(0.0, deadline - time.monotonic())) for part in parts]
    if not all(ended_well):
        sys.exit(1)

    logger.info("Aggregate sink stopped.")


if __name__ == "__main__":
    main()
