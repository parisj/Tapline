"""Kafka-based worker pool for job processing.

Workers consume from the jobs topic and execute algorithms.
Performance tuning via batch commits, I/O executor, and parallel uploads.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from contextvars import copy_context
from pathlib import Path
from typing import TYPE_CHECKING

from confluent_kafka import KafkaException

from src.domain.evaluation import AggregationType
from src.domain.events import EventType
from src.domain.results import Measurement
from src.domain.tasks import Task
from src.observability.metrics import (
    KAFKA_CONSUME_ERRORS,
    TASK_DURATION,
    TASKS_COMPLETED,
    TASKS_FAILED,
    WORKERS_ACTIVE,
)
from src.utils.logging import get_logger
from src.workers.input_file import path_in_folder, require_published_content
from src.workers.lifecycle import AlgoLifecycle
from src.workers.offload import ExecutionContext, LocalWorkerStrategy

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from concurrent.futures import Future

    from src.dispatch.dispatcher import Dispatcher
    from src.domain.events import EventEnvelope
    from src.domain.results import Artifact
    from src.storage.minio_service import MinioStorageService
    from src.storage.models import ObjectRef
    from src.streaming.config import KafkaConfig
    from src.streaming.consumer import EventConsumer
    from src.streaming.producer import DeliveryBatch, EventProducer

logger = get_logger(__name__)

# How long a stopping worker waits for the broker to confirm its last events
_DELIVERY_GRACE_SEC = 5.0

# How long a stop waits for running tasks. A task that takes longer runs again after the next start.
_WORKER_STOP_TIMEOUT_SEC = 12.0

# After this time, the worker of a task begins to hold its partitions. Not at once, because what was fetched ahead is
# then fetched again. The second number is for a short poll interval: a part of it.
_HOLD_AFTER_SEC = 1.0
_HOLD_AFTER_SHARE = 0.25

# Longest error text in TASK_FAILED. Kafka refuses an event above 1 MB, and the failure could then not be reported.
_MAX_ERROR_CHARS = 10_000


class WorkerDiedError(RuntimeError):
    """A worker thread ended with an exception; its cause says which."""


class KafkaWorkerPool:
    """Kafka-based worker pool using event streaming.

    Workers consume from the jobs topic and:
    1. Process jobs using algorithms
    2. Store artifacts to MinIO
    3. Publish results and metrics to Kafka
    4. Mark the job as processed once Kafka has confirmed those events

    A job whose events were not delivered is never committed: the worker dies, ``raise_if_worker_died`` tells the
    owner of the pool, and the job runs again after the restart.

    Features:
    - Partition-aware consumption for ordering
    - A task can take as long as it needs: its worker keeps showing Kafka that it is alive
    - Offset commits after a number of messages or an interval, whichever comes first
    - Dedicated I/O executor for file reads
    - Parallel artifact uploads
    """

    def __init__(
        self,
        kafka_config: KafkaConfig,
        dispatcher: Dispatcher,
        storage: MinioStorageService,
        producer: EventProducer,
        directories: Mapping[str, Path],
        max_workers: int,
        commit_batch_size: int = 10,
        io_workers: int = 4,
        artifact_upload_workers: int = 4,
        commit_interval_sec: float = 5.0,
    ) -> None:
        self._kafka_config = kafka_config
        self._dispatcher = dispatcher
        self._storage = storage
        self._producer = producer
        self._directories = directories
        self._max_workers = max_workers

        # Performance tuning
        self._commit_batch_size = max(1, commit_batch_size)
        self._commit_interval_sec = commit_interval_sec
        self._io_workers = max(0, io_workers)
        self._artifact_upload_workers = max(0, artifact_upload_workers)

        self._stop = threading.Event()
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="KafkaWorker",
        )
        # Tasks run in threads of their own, so that their worker can go on talking to Kafka
        self._task_executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="KafkaWorkerTask")
        self._tasks: dict[str, Future[bool]] = {}  # by event id, until the event is marked as processed
        self._tasks_lock = threading.Lock()
        self._hold_after_sec = min(
            _HOLD_AFTER_SEC, kafka_config.consumer_max_poll_interval_ms / 1000 * _HOLD_AFTER_SHARE
        )
        self._lifecycle = AlgoLifecycle()
        self._strategy = LocalWorkerStrategy()

        # Dedicated I/O executor for file reads (reduces worker thread blocking)
        self._io_executor: ThreadPoolExecutor | None = None
        if self._io_workers > 0:
            self._io_executor = ThreadPoolExecutor(
                max_workers=self._io_workers,
                thread_name_prefix="IOWorker",
            )

        # For all workers together, because starting threads for every task takes longer than a small upload
        self._upload_executor: ThreadPoolExecutor | None = None
        if self._artifact_upload_workers > 0:
            self._upload_executor = ThreadPoolExecutor(
                max_workers=max_workers * self._artifact_upload_workers,
                thread_name_prefix="ArtifactUpload",
            )

        # Per-worker consumers (created on start)
        self._consumers: list[EventConsumer] = []

        self._futures: list[Future[None]] = []

        # Event to signal when workers are ready (have partitions assigned)
        self._ready = threading.Event()
        self._ready_count = 0
        self._ready_lock = threading.Lock()

        logger.info(
            "KafkaWorkerPool initialized: max_workers=%d, commit_batch_size=%d, "
            "io_workers=%d, artifact_upload_workers=%d",
            max_workers,
            self._commit_batch_size,
            self._io_workers,
            self._artifact_upload_workers,
        )

    def start(self, wait_for_ready: bool = True, ready_timeout: float = 30.0) -> None:
        """Start worker threads.

        Args:
            wait_for_ready: If True, wait for workers to have partitions assigned
            ready_timeout: Maximum time to wait for workers to be ready

        """
        from src.streaming.consumer import EventConsumer

        # All workers share the same consumer group for load balancing
        # Kafka will distribute partitions among consumers in the same group
        for i in range(self._max_workers):
            consumer = EventConsumer(
                config=self._kafka_config,
                topics=[self._kafka_config.topic_jobs],
                group_id=self._kafka_config.consumer_group_id,  # Same group for all
                on_assign_callback=lambda partitions: self._signal_ready(),
            )
            self._consumers.append(consumer)
            self._futures.append(self._executor.submit(self._worker_loop, consumer, i))

        logger.info("Started %d Kafka workers", self._max_workers)

        # Wait for workers to be ready (have partitions assigned)
        if wait_for_ready:
            logger.info("Waiting for workers to join consumer group...")
            if self._ready.wait(timeout=ready_timeout):
                logger.info("Workers ready with partitions assigned")
            else:
                logger.warning(
                    "Timeout waiting for workers to be ready after %.1fs",
                    ready_timeout,
                )

    def stop(self) -> None:
        """Stop all workers gracefully."""
        logger.info("Stopping KafkaWorkerPool...")
        self._stop.set()

        # Stop all consumers
        for consumer in self._consumers:
            consumer.stop()

        busy = wait(self._futures, timeout=_WORKER_STOP_TIMEOUT_SEC).not_done
        if busy:
            logger.error("%d workers did not stop in time; their tasks run again after the next start", len(busy))
        self._executor.shutdown(wait=not busy, cancel_futures=True)
        with self._tasks_lock:
            is_running = any(not task.done() for task in self._tasks.values())
        self._task_executor.shutdown(wait=not is_running, cancel_futures=True)
        if self._io_executor is not None:
            self._io_executor.shutdown(wait=not busy)
        if self._upload_executor is not None:
            self._upload_executor.shutdown(wait=not is_running)

        # At the same time, because each one can wait for a broker that is away. The consumer of a busy worker stays
        # open: it is in use, and its task must not be committed.
        idle = [c for c, future in zip(self._consumers, self._futures, strict=False) if future not in busy]
        if idle:
            with ThreadPoolExecutor(max_workers=len(idle), thread_name_prefix="ConsumerClose") as closing:
                list(closing.map(lambda consumer: consumer.close(), idle))

        self._consumers.clear()
        logger.info("KafkaWorkerPool stopped")

    def raise_if_worker_died(self) -> None:
        """Raise if a worker thread ended with an exception.

        Raises:
            WorkerDiedError: With the exception that ended the thread as its cause

        """
        for worker_id, future in enumerate(self._futures):
            if not future.done() or future.cancelled():
                continue
            error = future.exception()
            if error is not None:
                msg = f"Worker {worker_id} died: {error!r}"
                raise WorkerDiedError(msg) from error

    def _signal_ready(self) -> None:
        """Signal that a worker is ready (has partitions assigned)."""
        with self._ready_lock:
            self._ready_count += 1
            # Signal ready when at least one worker has partitions
            # (Kafka will distribute among workers based on partitions)
            if self._ready_count >= 1 and not self._ready.is_set():
                self._ready.set()

    def _worker_loop(self, consumer: EventConsumer, worker_id: int) -> None:
        """Main worker loop consuming from Kafka."""
        logger.info("Worker %d started", worker_id)

        uncommitted = 0
        last_commit = time.monotonic()

        def commit_if_due() -> None:
            nonlocal uncommitted, last_commit
            interval_over = time.monotonic() - last_commit >= self._commit_interval_sec
            if uncommitted >= self._commit_batch_size or interval_over:
                self._commit(consumer, worker_id)
                uncommitted = 0
                last_commit = time.monotonic()

        while not self._stop.is_set():
            event = consumer.poll(timeout=1.0)
            if event is not None:
                # A message that is not marked is read again after the restart
                if self._stop.is_set():
                    break
                if event.event_type == EventType.TASK_CREATED:
                    if not self._run_task(consumer, event, worker_id, meanwhile=commit_if_due):
                        break
                else:
                    consumer.mark_processed()
                uncommitted += 1
            commit_if_due()

        # stop() closes the consumer, which commits the rest
        logger.info("Worker %d stopped", worker_id)

    def _commit(self, consumer: EventConsumer, worker_id: int) -> None:
        try:
            consumer.commit_processed()
        except KafkaException as e:
            logger.warning("Worker %d: commit failed, trying again with the next one: %s", worker_id, e)

    def _run_task(
        self, consumer: EventConsumer, event: EventEnvelope, worker_id: int, meanwhile: Callable[[], None]
    ) -> bool:
        """Run a task, keep the partitions of the worker for as long as it takes, and mark its message.

        A partition can move to another worker while its task runs, for example when a worker joins. That one then gets
        the same message. It waits for the task that runs already, instead of running it a second time.

        Args:
            consumer: The consumer the message came from
            event: The task
            worker_id: Number of the worker
            meanwhile: Called again and again while a long task runs

        Returns:
            True if the task is done with, False if the pool stopped before Kafka confirmed

        Raises:
            DeliveryError: Kafka did not take an event, so the outcome of the task is not recorded

        """
        with self._tasks_lock:
            task = self._tasks.get(event.event_id)
            if task is None:
                context = copy_context()  # with the correlation id of the message
                task = self._task_executor.submit(context.run, self._handle_task, consumer, event, worker_id)
                self._tasks[event.event_id] = task
        while not wait([task], timeout=self._hold_after_sec).done:
            consumer.hold()
            meanwhile()
        if not task.result():
            return False
        consumer.mark_processed()
        if consumer.is_current_ours:  # Otherwise the worker that has the partition now will ask for the outcome.
            with self._tasks_lock:
                self._tasks.pop(event.event_id, None)
        return True

    def _handle_task(self, consumer: EventConsumer, event: EventEnvelope, worker_id: int) -> bool:
        """Process a task and wait until everything it produced is delivered.

        Returns:
            True if the task is done with, False if the pool stopped before Kafka confirmed

        Raises:
            DeliveryError: Kafka did not take an event, so the outcome of this one is not recorded

        """
        with self._producer.track_deliveries() as deliveries:
            self._process_job_event(consumer, event, worker_id)
        return self._wait_delivered(deliveries, worker_id)

    def _wait_delivered(self, deliveries: DeliveryBatch, worker_id: int) -> bool:
        # Ends by itself: the client gives up on a message after its delivery timeout
        give_up_at: float | None = None
        while not self._producer.wait_delivered(deliveries, timeout=0.5):
            if not self._stop.is_set():
                continue
            give_up_at = give_up_at or time.monotonic() + _DELIVERY_GRACE_SEC
            if time.monotonic() >= give_up_at:
                logger.warning("Worker %d stops before its last events were confirmed; the job runs again", worker_id)
                return False
        return True

    def _process_job_event(
        self,
        consumer: EventConsumer,
        event: EventEnvelope,
        worker_id: int,
    ) -> None:
        """Process a TASK_CREATED event."""
        source_id = event.source_id
        try:
            job = _task_from(event)
        except (KeyError, TypeError, ValueError) as e:
            # Without a task id there is nothing to report as failed
            logger.exception("Worker %d skipped an invalid task at %s: %r", worker_id, consumer.position, e)
            KAFKA_CONSUME_ERRORS.labels(topic=self._kafka_config.topic_jobs, error_type="invalid_task").inc()
            return

        logger.info(
            "Worker %d processing job: %s",
            worker_id,
            job.task_id,
        )

        WORKERS_ACTIVE.labels(worker_id=str(worker_id)).inc()
        processor_name: str | None = None
        processor_version: str | None = None
        try:
            plan = self._dispatcher.dispatch(job)
            processor_name = plan.processor.name
            processor_version = plan.processor.version

            self._lifecycle.ensure_initialized(plan)

            self._producer.publish_job_started(
                source_id=source_id,
                task_id=job.task_id,
                key=job.file_hash,
                processor_name=processor_name,
                processor_version=processor_version,
            )

            # Read image data (using I/O executor if available for non-blocking reads)
            image_bytes = self._read_file(str(path_in_folder(job, self._directories)))
            require_published_content(job, image_bytes)

            # Execute algorithm
            context = ExecutionContext(
                job=job,
                algo=plan.processor,
                settings=dict(plan.settings),
                image_bytes=image_bytes,
            )

            exec_result = self._strategy.execute(context)

            if exec_result.error is not None:
                raise exec_result.error

            result = exec_result.result

            # Store artifacts to MinIO (parallel upload for performance)
            artifact_refs: list[str] = []
            if result and result.artifacts:
                artifact_refs = self._store_artifacts_parallel(
                    list(result.artifacts),
                    job.task_id,
                    source_id,
                    processor_name,
                    processor_version,
                )

            # Publish RESULT_PRODUCED
            self._producer.publish_result_produced(
                source_id=source_id,
                task_id=job.task_id,
                processor_name=processor_name,
                processor_version=processor_version,
                metric_count=len(result.metrics) if result and result.metrics else 0,
                artifact_refs=artifact_refs,
            )

            # Publish individual metrics for Flink aggregation
            if result and result.metrics:
                for metric_name, metric_value in result.metrics.items():
                    if isinstance(metric_value, Measurement):
                        self._producer.publish_metric_emitted(
                            source_id=source_id,
                            task_id=job.task_id,
                            processor_name=processor_name,
                            processor_version=processor_version,
                            metric_name=metric_name,
                            value=metric_value.value,
                            aggregation_mask=int(metric_value.aggregation.value),
                            meta=dict(metric_value.meta) if metric_value.meta else None,
                            directory_key=job.directory_key,
                        )

            # Emit job_duration as a metric for dashboard display
            self._producer.publish_metric_emitted(
                source_id=source_id,
                task_id=job.task_id,
                processor_name=processor_name,
                processor_version=processor_version,
                metric_name="task_duration_ms",
                value=exec_result.duration_ms,
                aggregation_mask=int(AggregationType.STATS | AggregationType.HISTOGRAM),
                meta={"unit": "milliseconds", "description": "Total task processing time"},
                directory_key=job.directory_key,
            )

            # Publish JOB_COMPLETED
            self._producer.publish_job_completed(
                source_id=source_id,
                task_id=job.task_id,
                key=job.file_hash,
                processor_name=processor_name,
                processor_version=processor_version,
                duration_ms=exec_result.duration_ms,
            )

            # Record task duration and completion metrics
            TASK_DURATION.labels(processor_name=processor_name).observe(
                exec_result.duration_ms / 1000.0,  # Convert ms to seconds
            )
            TASKS_COMPLETED.labels(
                directory_key=job.directory_key,
                processor_name=processor_name,
                processor_version=processor_version,
            ).inc()

            logger.info(
                "Worker %d completed job %s in %.2fms",
                worker_id,
                job.task_id,
                exec_result.duration_ms,
            )

        except KeyboardInterrupt:
            raise
        # A processor can raise anything, also what is no Exception (see LocalWorkerStrategy)
        except BaseException as e:
            error = _error_text(e)
            logger.exception("Worker %d failed job %s: %s", worker_id, job.task_id, error)

            error_type = type(e).__name__

            self._producer.publish_job_failed(
                source_id=source_id,
                task_id=job.task_id,
                key=job.file_hash,
                error=error,
                processor_name=processor_name,
                processor_version=processor_version,
                error_type=error_type,
            )

            # Record task failure metrics
            TASKS_FAILED.labels(
                directory_key=job.directory_key,
                processor_name=processor_name or "unknown",
                error_type=error_type,
            ).inc()
        finally:
            # Always decrement active workers when done
            WORKERS_ACTIVE.labels(worker_id=str(worker_id)).dec()

    def _read_file(self, path: str, timeout: float = 30.0) -> bytes:
        """Read file contents, using I/O executor if available.

        Args:
            path: Path to file to read
            timeout: Maximum time to wait for read (seconds)

        Returns:
            File contents as bytes

        """
        if self._io_executor is not None:
            # Non-blocking read using dedicated I/O thread pool
            future = self._io_executor.submit(Path(path).read_bytes)
            return future.result(timeout=timeout)
        # Synchronous read (fallback)
        return Path(path).read_bytes()

    def _store_artifacts_parallel(
        self,
        artifacts: list[Artifact],
        task_id: str,
        source_id: str,
        processor_name: str,
        processor_version: str,
    ) -> list[str]:
        """Store artifacts to MinIO and announce each one, in the order given.

        Uploads run in parallel unless the pool has no upload workers. If one of them fails, its exception is raised
        and nothing is announced: a task without its artifacts is a failed task.

        Args:
            artifacts: List of Artifact objects to store
            task_id: Job ID for metadata
            source_id: Source ID for event publishing
            processor_name: Processor name for metadata
            processor_version: Processor version for metadata

        Returns:
            List of content hashes for stored artifacts

        """
        to_store = [(a, a.data) for a in artifacts if a.data]
        if not to_store:
            return []

        def upload(item: tuple[Artifact, bytes]) -> ObjectRef:
            artifact, data = item
            return self._storage.store(
                data=data,
                bucket=self._storage.buckets["artifacts"],
                mime=artifact.mime,
                metadata={
                    "task_id": task_id,
                    "name": artifact.name,
                    "processor_name": processor_name,
                    "processor_version": processor_version,
                },
            )

        if self._upload_executor is None or len(to_store) == 1:
            stored = [upload(item) for item in to_store]
        else:
            uploads = [self._upload_executor.submit(upload, item) for item in to_store]
            # When one fails, those that wait are left out and those that run end first: nothing of a task goes on after
            # it was reported as failed.
            running = wait(uploads, return_when=FIRST_EXCEPTION).not_done
            wait([one for one in running if not one.cancel()])
            failed = next((one for one in uploads if not one.cancelled() and one.exception()), None)
            stored = [one.result() for one in ([failed] if failed else uploads)]

        for (artifact, _), obj_ref in zip(to_store, stored, strict=True):
            self._producer.publish_artifact_stored(
                source_id=source_id,
                content_hash=obj_ref.content_hash,
                bucket=obj_ref.bucket,
                key=obj_ref.key,
                size=obj_ref.size,
                mime=artifact.mime,
                source_task_id=task_id,
            )

        return [obj_ref.content_hash for obj_ref in stored]


def _error_text(error: BaseException) -> str:
    """Describe an exception for TASK_FAILED: its message, or its type when it has none."""
    try:
        text = str(error) or repr(error)
    except Exception as e:
        text = f"{type(error).__name__} without a readable message ({type(e).__name__})"
    if len(text) > _MAX_ERROR_CHARS:
        text = f"{text[:_MAX_ERROR_CHARS]}... ({len(text)} characters)"
    return text


def _task_from(event: EventEnvelope) -> Task:
    """Read the task out of a TASK_CREATED event.

    Raises:
        KeyError, TypeError, ValueError: A field is missing or is not a text that can be sent on

    """
    fields = {name: event.payload[name] for name in ("task_id", "directory_key", "path", "fingerprint")}
    file_hash = event.payload.get("file_hash")
    texts = {**fields, "source_id": event.source_id, "file_hash": "" if file_hash is None else file_hash}
    for name, value in texts.items():
        if not isinstance(value, str):
            msg = f"{name} is not a text: {value!r}"
            raise TypeError(msg)
    # The Kafka keys of the events about this task; JSON also carries what is no UTF-8
    for key in (texts["source_id"], texts["file_hash"]):
        key.encode("utf-8")
    return Task(created_at_unix=event.timestamp.timestamp(), file_hash=file_hash, **fields)
