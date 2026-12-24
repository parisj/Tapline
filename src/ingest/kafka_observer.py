"""Finds new files in the watched directories and publishes a task for each."""

from __future__ import annotations

import hashlib
import threading
import time
from typing import TYPE_CHECKING

from confluent_kafka import KafkaException

from src.ingest.readiness import wait_for_file_ready
from src.observability.metrics import TASKS_CREATED
from src.streaming.producer import DeliveryError
from src.utils.hashing import compute_fingerprint
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from src.ingest.dedup import DedupCache
    from src.streaming.producer import EventProducer

logger = get_logger("pipeline.ingest.kafka_observer")


class ObserverDiedError(Exception):
    """The thread that looks for files ended with an exception."""


class KafkaDirectoryObserver:
    """Looks for files in one thread and publishes ``TASK_CREATED`` for each.

    A file counts as seen once Kafka has confirmed its task. One that cannot be read, or that Kafka did not take, is
    tried again with the next scan. Events are partitioned by directory to keep their order.
    """

    def __init__(
        self,
        directories: Mapping[str, Path],
        producer: EventProducer,
        dedup: DedupCache,
        allowed_exts: set[str],
        poll_interval_sec: float,
        max_wait_sec: float,
        stable_window_sec: float,
    ) -> None:
        self._directories = directories
        self._producer = producer
        self._dedup = dedup
        self._poll_interval_sec = poll_interval_sec
        self._allowed_exts = allowed_exts
        self._stop = threading.Event()
        self._seen_paths: dict[tuple[str, str], float] = {}
        self._missing: set[str] = set()
        self._max_wait_sec = max_wait_sec
        self._stable_window_sec = stable_window_sec

        self._error: Exception | None = None

        # Statistics
        self._jobs_published = 0
        self._files_skipped = 0

    def start(self) -> None:
        """Start observer in background thread."""
        t = threading.Thread(
            target=self._run,
            name="KafkaDirectoryObserver",
            daemon=True,
        )
        t.start()

    def stop(self) -> None:
        """Signal observer to stop."""
        self._stop.set()

    def raise_if_died(self) -> None:
        """Raise if the thread ended with an exception.

        Raises:
            ObserverDiedError: With the exception that ended the thread as its cause

        """
        if self._error is not None:
            msg = f"The search for files died: {self._error!r}"
            raise ObserverDiedError(msg) from self._error

    def _run(self) -> None:
        try:
            self._watch()
        except Exception as error:  # Reported by raise_if_died: a thread that ends silently looks like no new files.
            logger.exception("The search for files died")
            self._error = error

    def _watch(self) -> None:
        """Scan all directories again and again until stopped."""
        logger.info(
            "KafkaDirectoryObserver started for %d directories: %s",
            len(self._directories),
            ", ".join(f"{k}={v}" for k, v in self._directories.items()),
        )

        while not self._stop.is_set():
            for directory_key, root in self._directories.items():
                self._scan_dir(directory_key, root)
            time.sleep(self._poll_interval_sec)

        # Flush any pending messages before stopping
        self._producer.flush()
        logger.info(
            "KafkaDirectoryObserver stopped. Published %d jobs, skipped %d files.",
            self._jobs_published,
            self._files_skipped,
        )

    def _scan_dir(self, directory_key: str, root: Path) -> None:
        """Scan a directory for new/modified files."""
        if not root.exists():
            if directory_key not in self._missing:  # Said once, and not with every look into the folders.
                logger.error("The folder %s does not exist. Files are found as soon as it does", root)
                self._missing.add(directory_key)
            return
        self._missing.discard(directory_key)

        try:
            for path in root.rglob("*"):
                if self._stop.is_set():
                    return
                self._look_at(directory_key, path)
        except OSError as error:  # A directory can vanish while it is listed.
            logger.warning("Could not list all of %s, trying again: %s", root, error)

    def _look_at(self, directory_key: str, path: Path) -> None:
        """Publish a task for the file if it is new, ready and of an allowed type."""
        try:
            if path.suffix.lower() not in self._allowed_exts or not path.is_file():
                return
            mtime = path.stat().st_mtime
            key = (directory_key, str(path))
            last_mtime = self._seen_paths.get(key)
            if mtime == last_mtime:  # An older time is a change too, for example a file from a backup.
                return
            if not wait_for_file_ready(
                path=path,
                stable_window_sec=self._stable_window_sec,
                max_wait_sec=self._max_wait_sec,
            ):
                return
            fingerprint = compute_fingerprint(path)
            file_hash = self._compute_file_hash(path)
        except OSError as error:  # Deleted, moved or locked by whoever put it there.
            logger.warning("Could not read %s, trying again: %s", path, error)
            return

        if self._dedup.seen_recently(fingerprint):
            self._files_skipped += 1
        elif not self._publish(directory_key, path, fingerprint, file_hash):
            self._dedup.forget(fingerprint)
            return
        self._seen_paths[key] = mtime

    def _publish(self, directory_key: str, path: Path, fingerprint: str, file_hash: str) -> bool:
        """Publish the task and wait until Kafka has confirmed it. Returns False if it did not."""
        task_id = hashlib.sha256(f"{directory_key}|{path.resolve()}|{fingerprint}".encode()).hexdigest()
        try:
            with self._producer.track_deliveries() as deliveries:
                self._producer.publish_job_created(
                    source_id=directory_key,  # decides the partition
                    task_id=task_id,
                    directory_key=directory_key,
                    path=str(path),
                    fingerprint=fingerprint,
                    file_hash=file_hash,
                )
            # Ends by itself: the client gives up on a message after its delivery timeout.
            while not self._producer.wait_delivered(deliveries, timeout=0.5):
                if self._stop.is_set():
                    logger.warning("Stopped before Kafka confirmed the task for %s", path)
                    return False
        except (DeliveryError, KafkaException, BufferError) as error:
            logger.warning("Kafka did not take the task for %s, trying again: %s", path, error)
            return False
        TASKS_CREATED.labels(directory_key=directory_key).inc()
        self._jobs_published += 1
        logger.info("Published TASK_CREATED: task_id=%s, path=%s", task_id, path)
        return True

    def _compute_file_hash(self, path: Path) -> str:
        """Compute SHA-256 hash of file contents for audit trail."""
        sha256 = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                sha256.update(chunk)
        return sha256.hexdigest()

    @property
    def stats(self) -> dict[str, int]:
        """Get observer statistics."""
        return {
            "jobs_published": self._jobs_published,
            "files_skipped": self._files_skipped,
            "directories_watched": len(self._directories),
        }
