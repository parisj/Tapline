"""Unit tests for KafkaDirectoryObserver.

The observer scans configured directories, leaves out what was processed, and publishes
JOB_CREATED events to an EventProducer. All Kafka I/O is mocked; tests run
the internal _scan_dir method directly to avoid threading.
"""

from __future__ import annotations

import hashlib
import os
import time
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest
from confluent_kafka import KafkaException

from src.ingest import kafka_observer as kafka_observer_module
from src.ingest.kafka_observer import KafkaDirectoryObserver, ObserverDiedError
from src.ingest.memory import IngestMemory, forget
from src.observability.metrics import TASKS_CREATED
from src.streaming.producer import DeliveryError

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _memory_path(root: Path) -> Path:
    return (root if root.is_dir() else root.parent) / ".data" / "ingest.db"


def _make_observer(
    directories: dict[str, Path],
    *,
    producer: MagicMock | None = None,
    allowed_exts: set[str] | None = None,
    stable_window_sec: float = 0.0,
) -> tuple[KafkaDirectoryObserver, MagicMock]:
    """An observer with a real memory. A second one for the same directories is the pipeline after a restart."""
    producer = producer or MagicMock()
    observer = KafkaDirectoryObserver(
        directories=directories,
        producer=producer,
        memory=IngestMemory(_memory_path(next(iter(directories.values())))),
        endings=dict.fromkeys(directories, allowed_exts or {".png", ".jpg"}),
        poll_interval_sec=0.01,
        stable_window_sec=stable_window_sec,
    )
    return observer, producer


class TestKafkaDirectoryObserverInit:
    """Tests for constructor & initial state."""

    def test_init_sets_attributes(self, tmp_path: Path) -> None:
        observer, _ = _make_observer({"inbox": tmp_path})

        # Stats start at zero
        stats = observer.stats
        assert stats["jobs_published"] == 0
        assert stats["files_skipped"] == 0
        assert stats["directories_watched"] == 1

    def test_multiple_directories_counted(self, tmp_path: Path) -> None:
        d1 = tmp_path / "a"
        d2 = tmp_path / "b"
        d1.mkdir()
        d2.mkdir()

        observer, _ = _make_observer({"a": d1, "b": d2})

        assert observer.stats["directories_watched"] == 2


class TestKafkaDirectoryObserverScanDir:
    """Tests for the internal _scan_dir scanning logic."""

    def test_missing_directory_logs_and_returns(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        missing = tmp_path / "missing"
        observer, producer = _make_observer({"inbox": missing})

        # Should not raise
        observer._scan_dir("inbox", missing)

        producer.publish_job_created.assert_not_called()
        assert observer.stats["jobs_published"] == 0

    def test_a_missing_directory_is_reported_once_each_time_it_vanishes(self, tmp_path: Path) -> None:
        folder = tmp_path / "missing"
        observer, _ = _make_observer({"inbox": folder})

        with patch.object(kafka_observer_module, "logger") as logger:
            for _ in range(3):
                observer._scan_dir("inbox", folder)
            assert logger.error.call_count == 1
            folder.mkdir()
            observer._scan_dir("inbox", folder)
            folder.rmdir()
            observer._scan_dir("inbox", folder)
            assert logger.error.call_count == 2

    def test_publishes_for_new_file_with_allowed_ext(self, tmp_path: Path) -> None:
        file = tmp_path / "image.png"
        file.write_bytes(b"some image data")

        observer, producer = _make_observer({"inbox": tmp_path})

        observer._scan_dir("inbox", tmp_path)

        assert producer.publish_job_created.call_count == 1
        kwargs = producer.publish_job_created.call_args.kwargs
        assert kwargs["source_id"] == "inbox"
        assert kwargs["directory_key"] == "inbox"
        assert kwargs["path"] == str(file)
        assert isinstance(kwargs["fingerprint"], str)
        assert len(kwargs["fingerprint"]) == 64
        assert isinstance(kwargs["task_id"], str)
        assert len(kwargs["task_id"]) == 64
        assert isinstance(kwargs["file_hash"], str)
        assert len(kwargs["file_hash"]) == 64
        assert observer.stats["jobs_published"] == 1
        assert observer.stats["files_skipped"] == 0

    def test_counts_every_published_task_by_directory(self, tmp_path: Path) -> None:
        def created() -> float:
            return TASKS_CREATED.labels(directory_key="counted-inbox")._value.get()

        for name in ("a.png", "b.png", "c.txt"):
            (tmp_path / name).write_bytes(name.encode())
        observer, _ = _make_observer({"counted-inbox": tmp_path})
        before = created()

        observer._scan_dir("counted-inbox", tmp_path)
        observer._scan_dir("counted-inbox", tmp_path)

        assert created() - before == 2

    def test_does_not_count_a_task_that_was_not_published(self, tmp_path: Path) -> None:
        (tmp_path / "a.png").write_bytes(b"a")
        observer, producer = _make_observer({"failing-inbox": tmp_path})
        producer.publish_job_created.side_effect = RuntimeError("queue full")

        with pytest.raises(RuntimeError, match="queue full"):
            observer._scan_dir("failing-inbox", tmp_path)

        assert TASKS_CREATED.labels(directory_key="failing-inbox")._value.get() == 0

    def test_skips_files_with_disallowed_extension(self, tmp_path: Path) -> None:
        (tmp_path / "doc.txt").write_text("not an image")

        observer, producer = _make_observer({"inbox": tmp_path})

        observer._scan_dir("inbox", tmp_path)

        producer.publish_job_created.assert_not_called()
        assert observer.stats["jobs_published"] == 0

    def test_skips_subdirectories(self, tmp_path: Path) -> None:
        sub = tmp_path / "sub"
        sub.mkdir()

        observer, producer = _make_observer({"inbox": tmp_path})

        observer._scan_dir("inbox", tmp_path)

        producer.publish_job_created.assert_not_called()

    def test_recurses_into_subdirectories(self, tmp_path: Path) -> None:
        sub = tmp_path / "nested"
        sub.mkdir()
        nested_file = sub / "deep.png"
        nested_file.write_bytes(b"x")

        observer, producer = _make_observer({"inbox": tmp_path})

        observer._scan_dir("inbox", tmp_path)

        assert producer.publish_job_created.call_count == 1
        assert producer.publish_job_created.call_args.kwargs["path"] == str(nested_file)

    def test_does_not_republish_unchanged_file_on_second_scan(
        self,
        tmp_path: Path,
    ) -> None:
        file = tmp_path / "img.png"
        file.write_bytes(b"data")

        observer, producer = _make_observer({"inbox": tmp_path})

        observer._scan_dir("inbox", tmp_path)
        observer._scan_dir("inbox", tmp_path)

        # Only the first scan should publish; second scan sees unchanged mtime
        assert producer.publish_job_created.call_count == 1

    def test_a_content_that_was_processed_increments_files_skipped(self, tmp_path: Path) -> None:
        (tmp_path / "img.png").write_bytes(b"data")
        observer, producer = _make_observer({"inbox": tmp_path})
        observer._scan_dir("inbox", tmp_path)

        (tmp_path / "copy.png").write_bytes(b"data")
        observer._scan_dir("inbox", tmp_path)

        assert _published(producer) == ["img.png"]
        assert observer.stats["files_skipped"] == 1
        assert observer.stats["jobs_published"] == 1

    def test_file_disappears_between_listing_and_stat(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        file = tmp_path / "ghost.png"
        file.write_bytes(b"data")
        observer, producer = _make_observer({"inbox": tmp_path})
        real = kafka_observer_module._state_of

        def too_late(entry: object) -> object:
            file.unlink()
            return real(entry)

        monkeypatch.setattr(kafka_observer_module, "_state_of", too_late)

        observer._scan_dir("inbox", tmp_path)

        producer.publish_job_created.assert_not_called()

    def test_folders_below_are_searched_but_links_to_folders_are_not_followed(self, tmp_path: Path) -> None:
        inbox, elsewhere = tmp_path / "inbox", tmp_path / "elsewhere"
        for folder in (inbox / "a" / "b", inbox / "folder.png", elsewhere):
            folder.mkdir(parents=True)
        for file in (inbox / "a" / "b" / "deep.png", inbox / "folder.png" / "inner.png", elsewhere / "other.png"):
            file.write_bytes(str(file).encode())
        (inbox / "linked").symlink_to(elsewhere)
        (inbox / "circle").symlink_to(inbox)
        (elsewhere / "one.png").write_bytes(b"a link to a file is a file")
        (inbox / "link.png").symlink_to(elsewhere / "one.png")
        observer, producer = _make_observer({"inbox": inbox})

        observer._scan_dir("inbox", inbox)

        assert sorted(_published(producer)) == ["deep.png", "inner.png", "link.png"]

    def test_a_folder_that_may_not_be_read_does_not_hide_the_others(self, tmp_path: Path) -> None:
        (tmp_path / "a.png").write_bytes(b"a")
        (tmp_path / "closed").mkdir()
        observer, producer = _make_observer({"inbox": tmp_path})
        real = os.scandir

        def refuse(folder: str) -> object:
            if folder.endswith("closed"):
                raise PermissionError(folder)
            return real(folder)

        with patch.object(kafka_observer_module.os, "scandir", refuse):
            observer._scan_dir("inbox", tmp_path)

        assert _published(producer) == ["a.png"]

    def test_a_file_with_new_content_is_published_again(self, tmp_path: Path) -> None:
        file = tmp_path / "img.png"
        file.write_bytes(b"data")
        observer, producer = _make_observer({"inbox": tmp_path})
        observer._scan_dir("inbox", tmp_path)

        file.write_bytes(b"other data")
        observer._scan_dir("inbox", tmp_path)

        assert _published(producer) == ["img.png", "img.png"]

    def test_extension_check_is_case_insensitive(self, tmp_path: Path) -> None:
        file = tmp_path / "img.PNG"
        file.write_bytes(b"data")

        observer, producer = _make_observer({"inbox": tmp_path})

        observer._scan_dir("inbox", tmp_path)

        assert producer.publish_job_created.call_count == 1


class TestOnce:
    """AC-INGEST-1.3 and 1.4: what was processed is not processed again."""

    def test_a_restart_creates_no_tasks_and_reads_no_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in ("a.png", "b.png"):
            (tmp_path / name).write_bytes(name.encode())
        before, _ = _make_observer({"inbox": tmp_path})
        before._scan_dir("inbox", tmp_path)

        after, producer = _make_observer({"inbox": tmp_path})
        read = MagicMock(side_effect=AssertionError("a known file was read"))
        monkeypatch.setattr(after, "_compute_file_hash", read)
        for _ in range(3):
            after._scan_dir("inbox", tmp_path)

        assert _published(producer) == []
        read.assert_not_called()

    def test_a_file_put_there_while_the_pipeline_was_off_is_published(self, tmp_path: Path) -> None:
        (tmp_path / "a.png").write_bytes(b"a")
        _make_observer({"inbox": tmp_path})[0]._scan_dir("inbox", tmp_path)
        (tmp_path / "b.png").write_bytes(b"b")

        after, producer = _make_observer({"inbox": tmp_path})
        after._scan_dir("inbox", tmp_path)

        assert _published(producer) == ["b.png"]

    def test_another_name_or_time_is_not_another_file(self, tmp_path: Path) -> None:
        file = tmp_path / "a.png"
        file.write_bytes(b"same")
        observer, producer = _make_observer({"inbox": tmp_path})
        observer._scan_dir("inbox", tmp_path)

        os.utime(file, (1, 1))
        observer._scan_dir("inbox", tmp_path)
        file.rename(tmp_path / "b.png")
        observer._scan_dir("inbox", tmp_path)

        assert _published(producer) == ["a.png"]

    def test_the_same_content_twice_in_one_look_is_published_once(self, tmp_path: Path) -> None:
        for name in ("a.png", "b.png", "c.png"):
            (tmp_path / name).write_bytes(b"same")
        observer, producer = _make_observer({"inbox": tmp_path})

        for _ in range(3):
            observer._scan_dir("inbox", tmp_path)

        assert len(_published(producer)) == 1
        assert observer.stats["files_skipped"] == 2

    def test_two_folders_process_the_same_content_each_for_itself(self, tmp_path: Path) -> None:
        folders = {name: tmp_path / name for name in ("one", "two")}
        for folder in folders.values():
            folder.mkdir()
            (folder / "a.png").write_bytes(b"same")
        observer, producer = _make_observer(folders)

        for key, folder in folders.items():
            observer._scan_dir(key, folder)

        assert [call.kwargs["directory_key"] for call in producer.publish_job_created.call_args_list] == ["one", "two"]

    def test_a_task_kafka_did_not_confirm_is_not_remembered(self, tmp_path: Path) -> None:
        (tmp_path / "a.png").write_bytes(b"a")
        (tmp_path / "b.png").write_bytes(b"b")
        before, producer = _make_observer({"inbox": tmp_path})
        producer.wait_delivered.side_effect = [DeliveryError("gone"), True]
        before._scan_dir("inbox", tmp_path)
        failed = _published(producer)[0]

        after, producer = _make_observer({"inbox": tmp_path})
        after._scan_dir("inbox", tmp_path)

        assert _published(producer) == [failed]

    def test_a_folder_that_is_forgotten_is_processed_again_without_a_restart(self, tmp_path: Path) -> None:
        for name in ("a.png", "b.png"):
            (tmp_path / name).write_bytes(name.encode())
        observer, producer = _make_observer({"inbox": tmp_path})
        observer._scan_dir("inbox", tmp_path)

        forget(_memory_path(tmp_path), "inbox")
        observer._scan_dir("inbox", tmp_path)
        observer._scan_dir("inbox", tmp_path)

        assert sorted(_published(producer)) == ["a.png", "a.png", "b.png", "b.png"]

    def test_a_name_that_is_not_utf8_does_not_end_the_watching(self, tmp_path: Path) -> None:
        name = os.fsdecode(b"caf\xe9.png")
        (tmp_path / name).write_bytes(b"a")
        observer, producer = _make_observer({"inbox": tmp_path})

        observer._scan_dir("inbox", tmp_path)

        assert _published(producer) == [name]


class TestReadiness:
    """A file is used when it did not change between looks. Nobody waits for it meanwhile."""

    def test_a_file_that_grows_is_published_once_when_it_is_complete(self, tmp_path: Path, clock: list[float]) -> None:
        file = tmp_path / "a.png"
        observer, producer = _make_observer({"inbox": tmp_path}, stable_window_sec=1.0)

        for content in (b"1", b"12", b"123"):
            file.write_bytes(content)
            observer._scan_dir("inbox", tmp_path)
            clock[0] += 0.9
            observer._scan_dir("inbox", tmp_path)
        assert _published(producer) == []

        clock[0] += 0.2
        observer._scan_dir("inbox", tmp_path)

        assert _published(producer) == ["a.png"]
        assert producer.publish_job_created.call_args.kwargs["file_hash"] == hashlib.sha256(b"123").hexdigest()

    def test_a_file_that_changes_while_it_is_read_is_left_for_later(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        file = tmp_path / "a.png"
        file.write_bytes(b"1")
        observer, producer = _make_observer({"inbox": tmp_path})
        real = observer._compute_file_hash

        def grow_meanwhile(path: Path) -> str:
            content = real(path)
            file.write_bytes(b"1 and more")
            return content

        with monkeypatch.context() as growing:
            growing.setattr(observer, "_compute_file_hash", grow_meanwhile)
            observer._scan_dir("inbox", tmp_path)
        assert _published(producer) == []

        observer._scan_dir("inbox", tmp_path)

        assert _published(producer) == ["a.png"]

    def test_a_long_time_between_looks_does_not_hold_up_a_file(self, tmp_path: Path) -> None:
        """It takes two looks to see that a file stands still. The second one comes as soon as it can tell."""
        (tmp_path / "a.png").write_bytes(b"1")
        observer, producer = _make_observer({"inbox": tmp_path}, stable_window_sec=0.05)
        observer._poll_interval_sec = 3600
        observer.start()
        try:
            _wait_for(lambda: _published(producer) == ["a.png"])
        finally:
            observer.stop()
            assert observer.join(5)

    @pytest.fixture
    def clock(self, monkeypatch: pytest.MonkeyPatch) -> list[float]:
        now = [1000.0]
        monkeypatch.setattr(kafka_observer_module.time, "monotonic", lambda: now[0])
        return now


def test_a_thousand_files_are_published_in_under_five_seconds(tmp_path: Path) -> None:
    """AC-INGEST-1.5, with the settings the repository ships and a broker that answers at once."""
    for i in range(1000):
        (tmp_path / f"{i}.png").write_bytes(str(i).encode() * 100)
    observer, producer = _make_observer({"inbox": tmp_path}, stable_window_sec=0.05)
    observer._poll_interval_sec = 0.1
    started = time.monotonic()

    observer.start()
    _wait_for(lambda: observer.stats["jobs_published"] == 1000)

    assert time.monotonic() - started < 5
    observer.stop()
    assert observer.join(5)
    assert len(set(_published(producer))) == 1000


class TestComputeFileHash:
    """Tests for the internal _compute_file_hash helper."""

    def test_hash_is_64_hex_chars(self, tmp_path: Path) -> None:
        file = tmp_path / "x.png"
        file.write_bytes(b"hello world")

        observer, _ = _make_observer({"inbox": tmp_path})

        h = observer._compute_file_hash(file)
        assert isinstance(h, str)
        assert len(h) == 64
        int(h, 16)  # Valid hex

    def test_hash_is_deterministic(self, tmp_path: Path) -> None:
        file = tmp_path / "x.png"
        file.write_bytes(b"contents")

        observer, _ = _make_observer({"inbox": tmp_path})

        assert observer._compute_file_hash(file) == observer._compute_file_hash(file)

    def test_different_contents_yield_different_hash(self, tmp_path: Path) -> None:
        f1 = tmp_path / "a.png"
        f2 = tmp_path / "b.png"
        f1.write_bytes(b"one")
        f2.write_bytes(b"two")

        observer, _ = _make_observer({"inbox": tmp_path})

        assert observer._compute_file_hash(f1) != observer._compute_file_hash(f2)


class TestKafkaDirectoryObserverLifecycle:
    """Tests for start/stop/_run lifecycle."""

    def test_stop_sets_event(self, tmp_path: Path) -> None:
        observer, _ = _make_observer({"inbox": tmp_path})

        assert observer._stop.is_set() is False
        observer.stop()
        assert observer._stop.is_set() is True

    def test_run_exits_when_stopped_and_flushes_producer(
        self,
        tmp_path: Path,
    ) -> None:
        observer, producer = _make_observer({"inbox": tmp_path})

        observer.stop()  # signal stop before _run starts
        observer._run()  # should exit loop immediately and flush

        producer.flush.assert_called_once()

    def test_run_processes_files_then_flushes(self, tmp_path: Path) -> None:
        file = tmp_path / "x.png"
        file.write_bytes(b"data")

        observer, producer = _make_observer({"inbox": tmp_path})

        # Schedule stop to occur after first scan: monkeypatch poll sleep
        scan_count = {"n": 0}
        original_scan = observer._scan_dir

        def wrapped_scan(*args, **kwargs):  # type: ignore[no-untyped-def]
            original_scan(*args, **kwargs)
            scan_count["n"] += 1
            if scan_count["n"] >= 1:
                observer.stop()

        observer._scan_dir = wrapped_scan  # type: ignore[method-assign]

        observer._run()

        assert producer.publish_job_created.call_count == 1
        producer.flush.assert_called_once()


class TestFailures:
    """One file, or one publish, that goes wrong must not end the watching of all directories."""

    @pytest.mark.parametrize("error", [FileNotFoundError, PermissionError])
    @pytest.mark.parametrize("step", ["compute_fingerprint", "_compute_file_hash"])
    def test_a_file_that_cannot_be_read_is_left_out_and_tried_again(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str, error: type[OSError]
    ) -> None:
        for name in ("a.png", "b.png"):
            (tmp_path / name).write_bytes(name.encode())
        observer, producer = _make_observer({"inbox": tmp_path})
        owner = kafka_observer_module if step == "compute_fingerprint" else observer
        real = getattr(owner, step)

        def fail_for_a(path: Path) -> str:
            if path.name == "a.png":
                raise error
            return real(path)

        with monkeypatch.context() as broken:
            broken.setattr(owner, step, fail_for_a)
            observer._scan_dir("inbox", tmp_path)
        assert _published(producer) == ["b.png"]

        observer._scan_dir("inbox", tmp_path)
        assert _published(producer) == ["b.png", "a.png"]

    @pytest.mark.parametrize("error", [DeliveryError("gone"), KafkaException("queue"), BufferError()])
    @pytest.mark.parametrize("step", ["publish_job_created", "wait_delivered"])
    def test_a_file_kafka_did_not_take_is_published_again(self, tmp_path: Path, step: str, error: Exception) -> None:
        (tmp_path / "a.png").write_bytes(b"data")
        observer, producer = _make_observer({"inbox": tmp_path})
        created = TASKS_CREATED.labels(directory_key="inbox")
        before = created._value.get()
        getattr(producer, step).side_effect = [error, True]

        observer._scan_dir("inbox", tmp_path)
        assert created._value.get() == before
        observer._scan_dir("inbox", tmp_path)
        observer._scan_dir("inbox", tmp_path)

        assert _published(producer) == ["a.png", "a.png"]
        assert created._value.get() == before + 1

    def test_a_file_that_cannot_be_read_is_reported_once(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        (tmp_path / "a.png").write_bytes(b"a")
        observer, _ = _make_observer({"inbox": tmp_path})
        monkeypatch.setattr(observer, "_compute_file_hash", MagicMock(side_effect=PermissionError("no")))

        with patch.object(kafka_observer_module, "logger") as logger:
            for _ in range(3):
                observer._scan_dir("inbox", tmp_path)

        assert logger.warning.call_count == 1

    def test_a_task_that_is_confirmed_during_the_stop_is_remembered(self, tmp_path: Path) -> None:
        """Otherwise it is in Kafka, and is published a second time after the restart."""
        (tmp_path / "a.png").write_bytes(b"data")
        observer, producer = _make_observer({"inbox": tmp_path})
        answers = iter([False, False, True])

        def slow(*_: object, **__: object) -> bool:
            observer.stop()
            return next(answers)

        producer.wait_delivered.side_effect = slow
        observer._scan_dir("inbox", tmp_path)

        after, producer = _make_observer({"inbox": tmp_path})
        after._scan_dir("inbox", tmp_path)
        assert _published(producer) == []

    def test_a_stop_does_not_wait_for_a_broker_that_is_away(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(kafka_observer_module, "_DELIVERY_GRACE_SEC", 0.05)
        (tmp_path / "a.png").write_bytes(b"data")
        observer, producer = _make_observer({"inbox": tmp_path})

        def away(*_: object, **__: object) -> bool:
            observer.stop()
            return False

        producer.wait_delivered.side_effect = away

        observer._scan_dir("inbox", tmp_path)

        assert observer.stats["jobs_published"] == 0

    def test_a_directory_that_vanishes_during_the_scan_does_not_end_the_watching(self, tmp_path: Path) -> None:
        observer, _ = _make_observer({"inbox": tmp_path})

        with patch.object(kafka_observer_module.os, "scandir", side_effect=FileNotFoundError):
            observer._scan_dir("inbox", tmp_path)

    def test_a_watcher_that_died_is_reported(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        observer, _ = _make_observer({"inbox": tmp_path})
        observer.raise_if_died()
        monkeypatch.setattr(observer, "_scan_dir", MagicMock(side_effect=ZeroDivisionError))

        observer._run()

        with pytest.raises(ObserverDiedError) as died:
            observer.raise_if_died()
        assert isinstance(died.value.__cause__, ZeroDivisionError)


class TestLargeFolders:
    """The search goes on all the time, so what it costs while nothing happens counts most."""

    def test_the_pause_grows_with_the_time_a_look_takes(self, tmp_path: Path) -> None:
        observer, _ = _make_observer({"inbox": tmp_path})

        assert observer._pause(took=0.0) == observer._poll_interval_sec
        assert observer._pause(took=2.0) == pytest.approx(8.0)

    def test_while_files_arrive_the_next_look_comes_at_once(self, tmp_path: Path) -> None:
        (tmp_path / "a.png").write_bytes(b"a")
        observer, _ = _make_observer({"inbox": tmp_path})

        observer._scan_dir("inbox", tmp_path)

        assert observer._pause(took=2.0) == observer._poll_interval_sec

    def test_a_look_at_the_names_finds_new_files_and_asks_nothing_about_processed_ones(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for i in range(20):
            (tmp_path / f"{i}.png").write_bytes(b"%d" % i)
        observer, producer = _make_observer({"inbox": tmp_path})
        observer._scan_dir("inbox", tmp_path)
        real, asked = kafka_observer_module._state_of, []
        monkeypatch.setattr(kafka_observer_module, "_state_of", lambda file: asked.append(file.name) or real(file))

        (tmp_path / "new.png").write_bytes(b"new")
        observer._scan_dir("inbox", tmp_path, names_only=True)

        assert _published(producer)[20:] == ["new.png"]
        assert set(asked) == {"new.png"}

    def test_a_processed_file_that_was_taken_away_and_comes_back_changed_is_found_by_its_name(
        self, tmp_path: Path
    ) -> None:
        file = tmp_path / "a.png"
        file.write_bytes(b"first")
        observer, producer = _make_observer({"inbox": tmp_path})
        observer._scan_dir("inbox", tmp_path)
        file.unlink()
        observer._scan_dir("inbox", tmp_path, names_only=True)

        file.write_bytes(b"second")
        observer._scan_dir("inbox", tmp_path, names_only=True)

        assert _published(producer) == ["a.png", "a.png"]

    @pytest.mark.parametrize(("took", "full_looks"), [(0.0, 10), (0.1, 1)])
    def test_processed_files_are_asked_about_less_often_when_that_takes_long(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, took: float, full_looks: int
    ) -> None:
        observer, _ = _make_observer({"inbox": tmp_path})
        now, looks = [100.0], []

        def scan(*_: object, names_only: bool) -> None:
            looks.append(names_only)
            now[0] += 0.0 if names_only else took
            if len(looks) == 10:
                observer.stop()

        monkeypatch.setattr(observer, "_scan_dir", scan)
        monkeypatch.setattr(kafka_observer_module.time, "perf_counter", lambda: now[0])
        monkeypatch.setattr(observer._stop, "wait", lambda _: None)

        observer._watch()

        assert looks.count(False) == full_looks
        assert looks[0] is False


def _wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.01)


def _published(producer: MagicMock) -> list[str]:
    return [call.kwargs["path"].rsplit("/", 1)[-1] for call in producer.publish_job_created.call_args_list]


class TestStatsProperty:
    """Tests for the stats property."""

    def test_stats_reflects_state(self, tmp_path: Path) -> None:
        observer, _ = _make_observer({"inbox": tmp_path})

        stats = observer.stats
        assert set(stats.keys()) == {
            "jobs_published",
            "files_skipped",
            "directories_watched",
        }
        assert all(isinstance(v, int) for v in stats.values())

    def test_stats_returns_new_dict(self, tmp_path: Path) -> None:
        observer, _ = _make_observer({"inbox": tmp_path})

        s1 = observer.stats
        s2 = observer.stats
        # Each call returns a fresh dict
        assert s1 == s2
        assert s1 is not s2
