"""Unit tests for KafkaWorkerPool.

Boundaries mocked: EventConsumer (created inside start()), EventProducer,
MinioStorageService, Dispatcher, Processor. The pool's threading,
batch-commit accounting, lifecycle, ready-event signaling, parallel artifact
upload, and the JOB_CREATED handler are exercised against the real code.
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from src.dispatch.dispatcher import DispatchPlan
from src.domain.evaluation import AggregationType
from src.domain.events import EventEnvelope, EventType
from src.domain.results import Artifact, Measurement, ProcessorResult
from src.workers.kafka_pool import KafkaWorkerPool
from tests.unit.kafka_doubles import FakeConsumerClient, FakeMessage, event_consumer

EVERYWHERE = {"inbox": Path("/")}  # which files a worker may read is tested in test_workers_delivery.py


@dataclass
class MockKafkaConfig:
    """Minimal KafkaConfig stand-in for KafkaWorkerPool."""

    bootstrap_servers: str = "localhost:9092"
    client_id: str = "test-client"
    consumer_group_id: str = "test-group"
    topic_jobs: str = "tapline.jobs"
    topic_results: str = "tapline.results"
    topic_metrics: str = "tapline.metrics"
    topic_aggregates: str = "tapline.aggregates"
    topic_audit_log: str = "tapline.audit"


def _make_processor(name: str = "proc", version: str = "1.0") -> MagicMock:
    proc = MagicMock()
    proc.name = name
    proc.version = version
    return proc


def _make_dispatcher(processor: MagicMock | None = None) -> MagicMock:
    if processor is None:
        processor = _make_processor()
    dispatcher = MagicMock()
    plan = DispatchPlan(processor=processor, settings={"setting": "v"})
    dispatcher.dispatch.return_value = plan
    return dispatcher


def _make_storage() -> MagicMock:
    storage = MagicMock()
    storage.buckets = {"artifacts": "tapline-artifacts"}

    # Mimic store() returning an ObjectRef-shaped object
    def store(data: bytes, bucket: str, mime: str, metadata: dict) -> MagicMock:
        ref = MagicMock()
        ref.content_hash = "hash-" + str(len(data))
        ref.bucket = bucket
        ref.key = "ab/cd/" + ref.content_hash
        ref.size = len(data)
        return ref

    storage.store.side_effect = store
    return storage


def _make_producer() -> MagicMock:
    return MagicMock()


def _make_job_event(task_id: str = "t-1", path: str = "/tmp/file.png") -> EventEnvelope:
    return EventEnvelope.create(
        event_type=EventType.TASK_CREATED,
        source_id="src",
        payload={
            "task_id": task_id,
            "directory_key": "inbox",
            "path": path,
            "fingerprint": "fp",
        },
        timestamp=datetime.now(UTC),
    )


class TestKafkaWorkerPoolInit:
    def test_clamps_negative_io_workers_to_zero(self) -> None:
        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=1,
            io_workers=-3,
        )
        try:
            assert pool._io_workers == 0
            assert pool._io_executor is None
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_clamps_negative_artifact_upload_workers_to_zero(self) -> None:
        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=1,
            artifact_upload_workers=-5,
        )
        try:
            assert pool._artifact_upload_workers == 0
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_clamps_commit_batch_size_minimum_to_one(self) -> None:
        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=1,
            commit_batch_size=0,
        )
        try:
            assert pool._commit_batch_size == 1
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_creates_io_executor_when_io_workers_positive(self) -> None:
        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=1,
            io_workers=2,
        )
        try:
            assert pool._io_executor is not None
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)
            if pool._io_executor is not None:
                pool._io_executor.shutdown(wait=True)

    def test_initial_state(self) -> None:
        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=2,
        )
        try:
            assert pool._consumers == []
            assert not pool._stop.is_set()
            assert not pool._ready.is_set()
            assert pool._ready_count == 0
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)


class TestStartAndStop:
    @patch("src.streaming.consumer.Consumer")
    def test_start_creates_one_consumer_per_worker(
        self,
        mock_consumer_cls: MagicMock,
    ) -> None:
        mock_consumer_cls.return_value = MagicMock()

        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=3,
            io_workers=0,
        )

        # We patch the imported class inside start().
        with patch("src.streaming.consumer.EventConsumer") as mock_event_consumer_cls:
            instances: list[MagicMock] = []

            def factory(*args: Any, **kwargs: Any) -> MagicMock:
                inst = MagicMock()
                inst.poll.return_value = None
                instances.append(inst)
                return inst

            mock_event_consumer_cls.side_effect = factory

            pool.start(wait_for_ready=False)
            # Give worker threads a moment to poll
            time.sleep(0.05)
            pool.stop()

        assert len(instances) == 3
        # Each consumer should have stop() and close() invoked during pool.stop()
        for inst in instances:
            inst.stop.assert_called()
            inst.close.assert_called()

    def test_stop_is_idempotent_on_consumers_when_no_start(self) -> None:
        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=1,
            io_workers=0,
        )

        # No consumers created — stop() should not raise
        pool.stop()

        assert pool._stop.is_set()
        assert pool._consumers == []

    def test_stop_clears_consumers_list(self) -> None:
        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=1,
            io_workers=0,
        )

        with patch("src.streaming.consumer.EventConsumer") as mock_event_consumer_cls:
            inst = MagicMock()
            inst.poll.return_value = None
            mock_event_consumer_cls.return_value = inst

            pool.start(wait_for_ready=False)
            time.sleep(0.05)
            pool.stop()

        assert pool._consumers == []

    def test_signal_ready_sets_event_on_first_signal(self) -> None:
        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=2,
            io_workers=0,
        )
        try:
            assert not pool._ready.is_set()
            pool._signal_ready()
            assert pool._ready.is_set()
            assert pool._ready_count == 1
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_signal_ready_increments_count_across_calls(self) -> None:
        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=3,
            io_workers=0,
        )
        try:
            pool._signal_ready()
            pool._signal_ready()
            pool._signal_ready()
            assert pool._ready_count == 3
            assert pool._ready.is_set()
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)


class TestReadFile:
    def test_read_file_synchronous_when_no_io_executor(self, tmp_path: Path) -> None:
        target = tmp_path / "data.bin"
        target.write_bytes(b"hello-world")

        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=1,
            io_workers=0,
        )
        try:
            data = pool._read_file(str(target))
            assert data == b"hello-world"
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_read_file_uses_io_executor_when_configured(self, tmp_path: Path) -> None:
        target = tmp_path / "data.bin"
        target.write_bytes(b"async-data")

        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=1,
            io_workers=2,
        )
        try:
            assert pool._io_executor is not None
            data = pool._read_file(str(target))
            assert data == b"async-data"
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)
            if pool._io_executor is not None:
                pool._io_executor.shutdown(wait=True)


class TestIsSlowJob:
    def _make_plan(self, name: str) -> DispatchPlan:
        return DispatchPlan(processor=_make_processor(name=name), settings={})

    def test_model_prefix_is_slow(self) -> None:
        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=1,
            io_workers=0,
        )
        try:
            assert pool._is_slow_job(self._make_plan("model_yolo")) is True
            assert pool._is_slow_job(self._make_plan("model_anything")) is True
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_non_model_prefix_is_not_slow(self) -> None:
        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=1,
            io_workers=0,
        )
        try:
            assert pool._is_slow_job(self._make_plan("analysis_probe")) is False
            assert pool._is_slow_job(self._make_plan("Model_uppercase")) is False
            assert pool._is_slow_job(self._make_plan("")) is False
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)


class TestStoreArtifacts:
    def _make_pool(self, artifact_upload_workers: int = 2) -> KafkaWorkerPool:
        return KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=_make_dispatcher(),
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=1,
            io_workers=0,
            artifact_upload_workers=artifact_upload_workers,
        )

    def test_empty_artifact_list_returns_empty(self) -> None:
        pool = self._make_pool()
        try:
            refs = pool._store_artifacts_parallel([], "t", "s", "p", "1.0")
            assert refs == []
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_artifacts_without_data_filtered_out(self) -> None:
        pool = self._make_pool()
        try:
            artifact = Artifact(name="empty", mime="image/png", data=None)
            refs = pool._store_artifacts_parallel(
                [artifact],
                "t",
                "s",
                "p",
                "1.0",
            )
            assert refs == []
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_parallel_store_returns_content_hashes(self) -> None:
        pool = self._make_pool(artifact_upload_workers=3)
        try:
            artifacts = [Artifact(name=f"a{i}", mime="image/png", data=b"x" * (i + 1)) for i in range(3)]
            refs = pool._store_artifacts_parallel(artifacts, "t", "s", "p", "1.0")
            assert len(refs) == 3
            # Each ref should reflect the deterministic content hash from MockStorage
            assert sorted(refs) == sorted(["hash-1", "hash-2", "hash-3"])
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_sequential_store_when_zero_upload_workers(self) -> None:
        pool = self._make_pool(artifact_upload_workers=0)
        try:
            artifacts = [
                Artifact(name="a", mime="image/png", data=b"abc"),
                Artifact(name="b", mime="image/png", data=b"de"),
            ]
            refs = pool._store_artifacts_parallel(artifacts, "t", "s", "p", "1.0")
            assert sorted(refs) == sorted(["hash-3", "hash-2"])
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    @pytest.mark.parametrize("artifact_upload_workers", [0, 2])
    def test_one_failed_upload_fails_the_call_and_announces_nothing(self, artifact_upload_workers: int) -> None:
        pool = self._make_pool(artifact_upload_workers=artifact_upload_workers)
        store = pool._storage.store.side_effect  # type: ignore[attr-defined]

        def store_all_but_y(data: bytes, **kwargs: Any) -> MagicMock:
            if data == b"y":
                msg = "bucket is gone"
                raise ConnectionError(msg)
            return store(data=data, **kwargs)

        pool._storage.store.side_effect = store_all_but_y  # type: ignore[attr-defined]
        try:
            artifacts = [Artifact(name=n, mime="image/png", data=n.encode()) for n in ("x", "y", "z")]
            with pytest.raises(ConnectionError, match="bucket is gone"):
                pool._store_artifacts_parallel(artifacts, "t", "s", "p", "1.0")
            pool._producer.publish_artifact_stored.assert_not_called()  # type: ignore[attr-defined]
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_uploads_that_have_not_begun_are_not_tried_after_a_failure(self) -> None:
        """With a storage that stays silent, each round would cost another minute."""
        pool = self._make_pool(artifact_upload_workers=2)
        pool._storage.store.side_effect = ConnectionError  # type: ignore[attr-defined]
        try:
            artifacts = [Artifact(name=str(n), mime="image/png", data=b"x") for n in range(200)]
            with pytest.raises(ConnectionError):
                pool._store_artifacts_parallel(artifacts, "t", "s", "p", "1.0")
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

        assert pool._storage.store.call_count < 100  # type: ignore[attr-defined]

    @pytest.mark.parametrize("artifact_upload_workers", [0, 2])
    def test_every_stored_artifact_is_announced(self, artifact_upload_workers: int) -> None:
        pool = self._make_pool(artifact_upload_workers=artifact_upload_workers)
        try:
            artifact = Artifact(name="a", mime="image/png", data=b"data")
            refs = pool._store_artifacts_parallel([artifact], "t-1", "src", "proc", "1.0")

            assert refs == ["hash-4"]
            pool._producer.publish_artifact_stored.assert_called_once()  # type: ignore[attr-defined]
            kwargs = pool._producer.publish_artifact_stored.call_args.kwargs  # type: ignore[attr-defined]
            assert kwargs["content_hash"] == "hash-4"
            assert kwargs["mime"] == "image/png"
            assert kwargs["source_task_id"] == "t-1"
            assert kwargs["source_id"] == "src"
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)


class TestProcessJobEvent:
    """Drive _process_job_event end-to-end against mocked external boundaries."""

    def _build_pool(
        self,
        processor: MagicMock | None = None,
        algo_result: ProcessorResult | None = None,
        algo_error: BaseException | None = None,
    ) -> tuple[KafkaWorkerPool, MagicMock]:
        proc = processor or _make_processor(name="analysis_probe", version="1.0")
        # Wire processor.run for the LocalWorkerStrategy
        if algo_error is not None:
            proc.run.side_effect = algo_error
        else:
            proc.run.return_value = algo_result or ProcessorResult()
        dispatcher = _make_dispatcher(processor=proc)
        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=dispatcher,
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=1,
            io_workers=0,
            artifact_upload_workers=0,
        )
        return pool, proc

    def test_happy_path_publishes_started_and_completed(self, tmp_path: Path) -> None:
        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        pool, _proc = self._build_pool(
            algo_result=ProcessorResult(),
        )
        try:
            mock_consumer = MagicMock()
            event = _make_job_event(task_id="task-A", path=str(f))

            pool._process_job_event(mock_consumer, event, worker_id=0)

            pool._producer.publish_job_started.assert_called_once()  # type: ignore[attr-defined]
            pool._producer.publish_job_completed.assert_called_once()  # type: ignore[attr-defined]
            pool._producer.publish_job_failed.assert_not_called()  # type: ignore[attr-defined]
            # Always emits task_duration_ms as a metric
            pool._producer.publish_metric_emitted.assert_called()  # type: ignore[attr-defined]
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_metrics_published_for_each_measurement(self, tmp_path: Path) -> None:
        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        measurements = {
            "m_one": Measurement(value=1.0, aggregation=AggregationType.STATS),
            "m_two": Measurement(value=2.5, aggregation=AggregationType.HISTOGRAM, meta={"u": "ms"}),
        }
        pool, _proc = self._build_pool(
            algo_result=ProcessorResult(metrics=measurements),
        )
        try:
            event = _make_job_event(path=str(f))
            pool._process_job_event(MagicMock(), event, worker_id=0)

            # Two user metrics + 1 task_duration_ms
            assert pool._producer.publish_metric_emitted.call_count == 3  # type: ignore[attr-defined]

            names = [
                call.kwargs["metric_name"]
                for call in pool._producer.publish_metric_emitted.call_args_list  # type: ignore[attr-defined]
            ]
            assert "m_one" in names
            assert "m_two" in names
            assert "task_duration_ms" in names
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_publishes_job_failed_when_algorithm_raises(self, tmp_path: Path) -> None:
        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        pool, _proc = self._build_pool(
            algo_error=RuntimeError("algo died"),
        )
        try:
            event = _make_job_event(task_id="task-bad", path=str(f))
            pool._process_job_event(MagicMock(), event, worker_id=0)

            pool._producer.publish_job_failed.assert_called_once()  # type: ignore[attr-defined]
            kwargs = pool._producer.publish_job_failed.call_args.kwargs  # type: ignore[attr-defined]
            assert kwargs["task_id"] == "task-bad"
            assert kwargs["error_type"] == "RuntimeError"
            assert "algo died" in kwargs["error"]
            pool._producer.publish_job_completed.assert_not_called()  # type: ignore[attr-defined]
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    @pytest.mark.parametrize(
        ("raised", "error_type"),
        [
            (AssertionError(), "AssertionError"),
            (MemoryError(), "MemoryError"),
            (SystemExit(1), "SystemExit"),
            (asyncio.CancelledError(), "CancelledError"),
            (ZeroDivisionError("division by zero"), "ZeroDivisionError"),
        ],
    )
    def test_any_exception_fails_the_task_with_its_own_type(
        self,
        tmp_path: Path,
        raised: BaseException,
        error_type: str,
    ) -> None:
        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        pool, _proc = self._build_pool(algo_error=raised)
        try:
            pool._process_job_event(MagicMock(), _make_job_event(path=str(f)), worker_id=0)

            pool._producer.publish_job_completed.assert_not_called()  # type: ignore[attr-defined]
            kwargs = pool._producer.publish_job_failed.call_args.kwargs  # type: ignore[attr-defined]
            assert kwargs["error_type"] == error_type
            assert kwargs["error"], "a failure without a message still has to say what happened"
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_a_huge_error_text_is_cut_so_that_kafka_takes_the_event(self, tmp_path: Path) -> None:
        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        pool, _proc = self._build_pool(algo_error=ValueError("x" * 1_200_000))
        try:
            pool._process_job_event(MagicMock(), _make_job_event(path=str(f)), worker_id=0)

            error = pool._producer.publish_job_failed.call_args.kwargs["error"]  # type: ignore[attr-defined]
            assert error == "x" * 10_000 + "... (1200000 characters)"
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_an_exception_that_cannot_be_printed_fails_only_its_task(self, tmp_path: Path) -> None:
        class UnprintableError(Exception):
            def __str__(self) -> str:
                raise RuntimeError

        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        pool, _proc = self._build_pool(algo_error=UnprintableError())
        try:
            pool._process_job_event(MagicMock(), _make_job_event(path=str(f)), worker_id=0)

            error = pool._producer.publish_job_failed.call_args.kwargs["error"]  # type: ignore[attr-defined]
            assert error == "UnprintableError without a readable message (RuntimeError)"
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    @pytest.mark.parametrize("artifact_upload_workers", [0, 2])
    def test_task_fails_when_an_artifact_cannot_be_stored(
        self,
        tmp_path: Path,
        artifact_upload_workers: int,
    ) -> None:
        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        artifact = Artifact(name="overlay", mime="image/png", data=b"png-bytes")
        pool, _proc = self._build_pool(algo_result=ProcessorResult(artifacts=(artifact,)))
        pool._artifact_upload_workers = artifact_upload_workers
        pool._storage.store.side_effect = ConnectionError("storage is down")  # type: ignore[attr-defined]
        try:
            pool._process_job_event(MagicMock(), _make_job_event(path=str(f)), worker_id=0)

            pool._producer.publish_result_produced.assert_not_called()  # type: ignore[attr-defined]
            pool._producer.publish_job_completed.assert_not_called()  # type: ignore[attr-defined]
            kwargs = pool._producer.publish_job_failed.call_args.kwargs  # type: ignore[attr-defined]
            assert kwargs["error_type"] == "ConnectionError"
            assert kwargs["error"] == "storage is down"
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_dispatcher_failure_published_as_job_failed_with_unknown_processor(
        self,
        tmp_path: Path,
    ) -> None:
        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        pool, _proc = self._build_pool()
        # Make dispatcher fail before processor metadata is captured
        pool._dispatcher.dispatch.side_effect = KeyError("no route")  # type: ignore[attr-defined]
        try:
            event = _make_job_event(path=str(f))
            pool._process_job_event(MagicMock(), event, worker_id=0)

            pool._producer.publish_job_failed.assert_called_once()  # type: ignore[attr-defined]
            kwargs = pool._producer.publish_job_failed.call_args.kwargs  # type: ignore[attr-defined]
            # processor_name/version remain None since dispatch failed first
            assert kwargs["processor_name"] is None
            assert kwargs["processor_version"] is None
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_slow_job_pauses_then_resumes_partition(self, tmp_path: Path) -> None:
        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        slow_proc = _make_processor(name="model_yolo", version="1")
        slow_proc.run.return_value = ProcessorResult()
        pool, _proc = self._build_pool(processor=slow_proc)
        try:
            mock_consumer = MagicMock()
            event = _make_job_event(path=str(f))

            pool._process_job_event(mock_consumer, event, worker_id=0)

            mock_consumer.pause_current.assert_called_once()
            mock_consumer.resume_current.assert_called_once()
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_slow_job_resumes_partition_even_on_failure(self, tmp_path: Path) -> None:
        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        slow_proc = _make_processor(name="model_yolo", version="1")
        slow_proc.run.side_effect = RuntimeError("boom")
        pool, _proc = self._build_pool(processor=slow_proc)
        try:
            mock_consumer = MagicMock()
            event = _make_job_event(path=str(f))

            pool._process_job_event(mock_consumer, event, worker_id=0)

            mock_consumer.pause_current.assert_called_once()
            mock_consumer.resume_current.assert_called_once()
            pool._producer.publish_job_failed.assert_called_once()  # type: ignore[attr-defined]
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_lifecycle_initializes_processor_once(self, tmp_path: Path) -> None:
        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        pool, proc = self._build_pool(
            algo_result=ProcessorResult(),
        )
        try:
            event = _make_job_event(path=str(f))

            pool._process_job_event(MagicMock(), event, worker_id=0)
            pool._process_job_event(MagicMock(), event, worker_id=0)
            pool._process_job_event(MagicMock(), event, worker_id=0)

            # Processor.initialize should be called exactly once (via AlgoLifecycle)
            assert proc.initialize.call_count == 1
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_result_with_artifacts_stores_them(self, tmp_path: Path) -> None:
        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        artifact = Artifact(name="overlay", mime="image/png", data=b"png-bytes")
        pool, _proc = self._build_pool(
            algo_result=ProcessorResult(artifacts=(artifact,)),
        )
        try:
            event = _make_job_event(path=str(f))
            pool._process_job_event(MagicMock(), event, worker_id=0)

            # publish_result_produced should be called with artifact_refs populated
            pool._producer.publish_result_produced.assert_called_once()  # type: ignore[attr-defined]
            kwargs = pool._producer.publish_result_produced.call_args.kwargs  # type: ignore[attr-defined]
            assert len(kwargs["artifact_refs"]) == 1
            # Storage.store should have been invoked
            pool._storage.store.assert_called()  # type: ignore[attr-defined]
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)


class TestWorkerLoopBatchCommits:
    """Exercise _worker_loop's batch-commit accounting against a fake consumer."""

    def _build_pool(self, commit_batch_size: int) -> tuple[KafkaWorkerPool, MagicMock]:
        proc = _make_processor(name="analysis_probe", version="1.0")
        proc.run.return_value = ProcessorResult()
        dispatcher = _make_dispatcher(processor=proc)
        pool = KafkaWorkerPool(
            kafka_config=MockKafkaConfig(),
            dispatcher=dispatcher,
            storage=_make_storage(),
            producer=_make_producer(),
            directories=EVERYWHERE,
            max_workers=1,
            io_workers=0,
            artifact_upload_workers=0,
            commit_batch_size=commit_batch_size,
        )
        return pool, proc

    def _run_loop(self, pool: KafkaWorkerPool, events: list[EventEnvelope]) -> list[int]:
        """Feed the events to one worker, stop it, and return the offsets it committed."""
        script = [FakeMessage(e.to_json().encode(), offset=i) for i, e in enumerate(events)]
        client = FakeConsumerClient([*script, pool._stop.set])
        consumer = event_consumer(client)
        pool._worker_loop(consumer, worker_id=0)
        consumer.close()  # done by pool.stop()
        return [offset for commit in client.commits for offset in commit.values()]

    @pytest.mark.parametrize(
        ("batch_size", "events", "commits"),
        [
            pytest.param(3, 6, [3, 6], id="exact batches"),
            pytest.param(5, 7, [5, 7], id="the stop commits the remainder"),
            pytest.param(1, 3, [1, 2, 3], id="every message"),
            pytest.param(10, 0, [], id="nothing processed"),
        ],
    )
    def test_commits_after_every_batch_and_at_the_stop(
        self,
        tmp_path: Path,
        batch_size: int,
        events: int,
        commits: list[int],
    ) -> None:
        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        pool, _proc = self._build_pool(commit_batch_size=batch_size)
        try:
            jobs = [_make_job_event(task_id=f"t-{i}", path=str(f)) for i in range(events)]
            assert self._run_loop(pool, jobs) == commits
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_non_job_created_events_count_toward_the_batch_but_are_not_processed(self) -> None:
        pool, _proc = self._build_pool(commit_batch_size=2)
        try:
            other_event = EventEnvelope.create(event_type=EventType.METRIC_EMITTED, source_id="src", payload={})

            assert self._run_loop(pool, [other_event, other_event]) == [2]
            pool._producer.publish_job_started.assert_not_called()  # type: ignore[attr-defined]
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_a_task_that_fails_does_not_kill_the_loop(self, tmp_path: Path) -> None:
        f = tmp_path / "i.png"
        f.write_bytes(b"img")
        pool, _proc = self._build_pool(commit_batch_size=2)
        try:
            plan = pool._dispatcher.dispatch.return_value  # type: ignore[attr-defined]
            pool._dispatcher.dispatch.side_effect = [KeyError("no route"), plan]  # type: ignore[attr-defined]

            events = [_make_job_event(task_id=f"t-{i}", path=str(f)) for i in range(2)]
            assert self._run_loop(pool, events) == [2]

            pool._producer.publish_job_failed.assert_called_once()  # type: ignore[attr-defined]
            pool._producer.publish_job_completed.assert_called_once()  # type: ignore[attr-defined]
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    def test_a_file_name_that_is_not_utf8_is_processed(self, tmp_path: Path) -> None:
        path = os.fsdecode(os.fsencode(tmp_path) + b"/caf\xe9.png")
        Path(path).write_bytes(b"img")
        pool, proc = self._build_pool(commit_batch_size=1)
        try:
            assert self._run_loop(pool, [_make_job_event(path=path)]) == [1]
            proc.run.assert_called_once()
            pool._producer.publish_job_completed.assert_called_once()  # type: ignore[attr-defined]
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)

    @pytest.mark.parametrize("payload", [{}, {"task_id": 7}, ["no", "mapping"], None])
    def test_an_invalid_task_is_skipped(self, payload: Any) -> None:
        pool, _proc = self._build_pool(commit_batch_size=1)
        try:
            event = replace(_make_job_event(), payload=payload)
            assert self._run_loop(pool, [event]) == [1]
            pool._producer.publish_job_failed.assert_not_called()  # type: ignore[attr-defined]
        finally:
            pool._executor.shutdown(wait=True, cancel_futures=True)


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-v"])
