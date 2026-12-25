"""Finds new files in the watched directories and publishes a task for each."""

from __future__ import annotations

import hashlib
import os
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from confluent_kafka import KafkaException

from src.dispatch.endings import takes
from src.ingest.memory import FileState, KnownFile
from src.observability.metrics import TASKS_CREATED
from src.streaming.producer import DeliveryError
from src.utils.hashing import compute_fingerprint
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping

    from src.ingest.memory import IngestMemory
    from src.streaming.producer import DeliveryBatch, EventProducer

logger = get_logger("pipeline.ingest.kafka_observer")

# Tasks that wait for Kafka at the same time. One by one, 1,000 files would take minutes.
_MOST_AT_ONCE = 500
# How long a stop waits for Kafka to confirm tasks that are on their way. An unconfirmed one is published again.
_DELIVERY_GRACE_SEC = 5.0
_SHORTEST_PAUSE_SEC = 0.01
# The search never ends, so in large folders it has to rest. After a look that found nothing to do, it does for this
# many times as long as the look took.
_REST_PER_LOOK = 4.0
# Asking for size and time of every file takes about ten times as long as listing their names. A new file has a new
# name. Whether a processed one has another content now is asked again after this many times as long as asking took,
# at the latest after half a minute.
_REST_PER_FULL_LOOK = 19.0
_LONGEST_REST_SEC = 30.0


class ObserverDiedError(Exception):
    """The thread that looks for files ended with an exception."""


@dataclass
class _Sight:
    """What the looks so far found out about one file."""

    state: FileState
    since: float  # when it was first seen like this
    is_done: bool
    is_reported: bool = False


@dataclass(frozen=True)
class _NewFile:
    path: Path
    sight: _Sight
    fingerprint: str
    content: str

    def known(self) -> KnownFile:
        return KnownFile(str(self.path.absolute()), self.sight.state, self.content)


class KafkaDirectoryObserver:
    """Looks for files in one thread and publishes ``TASK_CREATED`` for each content that is new in its directory.

    A file is used when it did not change between two looks. It counts as processed once Kafka has confirmed its task,
    and this is remembered over a restart. One that cannot be read, or that Kafka did not take, is tried again with the
    next look.
    """

    def __init__(
        self,
        directories: Mapping[str, Path],
        producer: EventProducer,
        memory: IngestMemory,
        endings: Mapping[str, Collection[str]],
        poll_interval_sec: float,
        stable_window_sec: float,
    ) -> None:
        self._directories = directories
        self._producer = producer
        self._memory = memory
        self._poll_interval_sec = poll_interval_sec
        self._endings = endings
        self._stable_window_sec = stable_window_sec
        self._stop = threading.Event()
        self._give_up_at: float | None = None
        self._thread: threading.Thread | None = None
        self._seen: dict[str, dict[str, _Sight]] = {}  # by directory and path, only files that are there
        self._is_settling = False
        self._has_read = False  # Whether the last look had to read a file
        self._missing: set[str] = set()

        self._error: Exception | None = None

        # Statistics
        self._jobs_published = 0
        self._files_skipped = 0

    @property
    def endings(self) -> Mapping[str, Collection[str]]:
        """Which files are looked for, by folder."""
        return self._endings

    def start(self) -> None:
        """Start observer in background thread."""
        self._thread = threading.Thread(
            target=self._run,
            name="KafkaDirectoryObserver",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        """Signal observer to stop."""
        self._stop.set()

    def join(self, timeout: float) -> bool:
        """Wait until the thread has ended after ``stop``. Returns whether it has."""
        if self._thread is None:
            return True
        self._thread.join(timeout)
        return not self._thread.is_alive()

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

        next_full_look = 0.0
        while not self._stop.is_set():
            self._is_settling = self._has_read = False
            began = time.perf_counter()
            is_full = began >= next_full_look
            for directory_key, root in self._directories.items():
                self._scan_dir(directory_key, root, names_only=not is_full)
            ended = time.perf_counter()
            if is_full:
                next_full_look = ended + min(_LONGEST_REST_SEC, _REST_PER_FULL_LOOK * (ended - began))
            self._stop.wait(self._pause(ended - began))

        # Flush any pending messages before stopping
        self._producer.flush(timeout=_DELIVERY_GRACE_SEC)
        logger.info(
            "KafkaDirectoryObserver stopped. Published %d jobs, skipped %d files.",
            self._jobs_published,
            self._files_skipped,
        )

    def _pause(self, took: float) -> float:
        """Return the time until the next look: shorter while a file only has to prove that it stands still."""
        if not self._is_settling:
            return self._poll_interval_sec if self._has_read else max(self._poll_interval_sec, _REST_PER_LOOK * took)
        return min(self._poll_interval_sec, max(self._stable_window_sec, _SHORTEST_PAUSE_SEC))

    def _scan_dir(self, directory_key: str, root: Path, *, names_only: bool = False) -> None:
        """Look at every file in a directory once, and publish those that are new and complete.

        With ``names_only``, a file that was processed counts as unchanged as long as it is there.
        """
        if not root.exists():
            if directory_key not in self._missing:  # Said once, and not with every look into the folders.
                logger.error("The folder %s does not exist. Files are found as soon as it does", root)
                self._missing.add(directory_key)
            return
        self._missing.discard(directory_key)
        if self._memory.refresh():
            self._seen.clear()

        before = self._seen.get(directory_key, {})
        now: dict[str, _Sight] = {}
        new: dict[str, _NewFile] = {}
        copies: list[_NewFile] = []
        try:
            for entry in _entries_below(root):
                if self._stop.is_set():
                    return
                last = before.get(entry.path)
                if names_only and last is not None and last.is_done:
                    now[entry.path] = last
                    continue
                sight = self._look_at(directory_key, entry, last)
                if sight is None:
                    continue
                now[entry.path] = sight
                if sight.is_done:
                    continue
                file = self._read(Path(entry.path), sight)
                if file is None:
                    continue
                if self._memory.knows_content(directory_key, file.content):
                    copies.append(file)
                else:
                    new.setdefault(file.content, file)  # The next look finds the others with this content.
                if len(new) >= _MOST_AT_ONCE:
                    self._finish(directory_key, list(new.values()), copies)
                    new, copies = {}, []
        except OSError as error:  # A directory can vanish while it is listed.
            logger.warning("Could not list all of %s, trying again: %s", root, error)
            now = before | now
        self._seen[directory_key] = now
        self._finish(directory_key, list(new.values()), copies)

    def _look_at(self, directory_key: str, entry: os.DirEntry[str], last: _Sight | None) -> _Sight | None:
        """Compare a file with the look before. Returns None for what is no file that is wanted here."""
        if not takes(entry.name, self._endings.get(directory_key, ())):
            return None
        try:
            state = _state_of(entry)
        except FileNotFoundError:  # Taken away since the directory was listed.
            return None
        except OSError as error:
            sight = last or _Sight(FileState(-1, -1), time.monotonic(), is_done=False)
            self._report(Path(entry.path), sight, error)
            return sight
        if state is None:
            return None
        if last is not None and last.state == state:  # An older time is a change too, such as a file from a backup.
            return last
        is_done = self._memory.knows_file(directory_key, str(Path(entry.path).absolute()), state)
        return _Sight(state, time.monotonic(), is_done)

    def _read(self, path: Path, sight: _Sight) -> _NewFile | None:
        """Read a file that is not processed yet. Returns None if it does not stand still or cannot be read."""
        if time.monotonic() - sight.since < self._stable_window_sec:
            self._is_settling = True
            return None
        self._has_read = True
        try:
            content = self._compute_file_hash(path)
            if _state_of(path) != sight.state:  # It grew meanwhile. The next look sees its new size.
                return None
            fingerprint = compute_fingerprint(path)
        except OSError as error:  # Deleted, moved or locked by whoever put it there.
            self._report(path, sight, error)
            return None
        return _NewFile(path, sight, fingerprint, content)

    def _report(self, path: Path, sight: _Sight, error: OSError) -> None:
        if not sight.is_reported:  # Once, and not with every look.
            sight.is_reported = True
            logger.warning("Could not read %s, trying again: %s", path, error)

    def _finish(self, directory_key: str, new: list[_NewFile], copies: list[_NewFile]) -> None:
        """Publish the new files. Remember those Kafka confirmed, and the copies of what was processed before."""
        done = [*self._publish(directory_key, new), *copies]
        if not done:
            return
        self._files_skipped += len(copies)
        self._memory.remember(directory_key, [file.known() for file in done])
        for file in done:
            file.sight.is_done = True

    def _publish(self, directory_key: str, files: list[_NewFile]) -> list[_NewFile]:
        """Publish a task for each file and wait for Kafka. Returns the files whose task is confirmed."""
        waiting: list[tuple[_NewFile, str, DeliveryBatch]] = []
        confirmed: list[_NewFile] = []
        errors: list[Exception] = []
        for file in files:
            task_id = _task_id(directory_key, file)
            try:
                with self._producer.track_deliveries() as deliveries:
                    self._producer.publish_job_created(
                        source_id=directory_key,
                        task_id=task_id,
                        directory_key=directory_key,
                        path=str(file.path),
                        fingerprint=file.fingerprint,
                        file_hash=file.content,
                    )
            except (DeliveryError, KafkaException, BufferError) as error:
                errors.append(error)
                continue
            waiting.append((file, task_id, deliveries))

        for file, task_id, deliveries in waiting:
            try:
                if not self._is_confirmed(deliveries):
                    continue
            except (DeliveryError, KafkaException, BufferError) as error:
                errors.append(error)
                continue
            TASKS_CREATED.labels(directory_key=directory_key).inc()
            self._jobs_published += 1
            logger.info("Published TASK_CREATED: task_id=%s, path=%s", task_id, file.path)
            confirmed.append(file)

        if errors:
            logger.warning(
                "Kafka did not take %d of %d tasks for %s, trying again: %s",
                len(errors),
                len(files),
                directory_key,
                errors[0],
            )
        elif len(confirmed) < len(files):
            logger.warning("Stopped before Kafka confirmed %d tasks for %s", len(files) - len(confirmed), directory_key)
        return confirmed

    def _is_confirmed(self, deliveries: DeliveryBatch) -> bool:
        """Wait until Kafka has confirmed. Returns False if it did not before the stop ran out of time."""
        # Ends by itself: the client gives up on a message after its delivery timeout.
        while not self._producer.wait_delivered(deliveries, timeout=0.5):
            if self._stop.is_set():
                self._give_up_at = self._give_up_at or time.monotonic() + _DELIVERY_GRACE_SEC
                if time.monotonic() >= self._give_up_at:
                    return False
        return True

    def _compute_file_hash(self, path: Path) -> str:
        """Compute SHA-256 hash of file contents."""
        with path.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()

    @property
    def stats(self) -> dict[str, int]:
        """Get observer statistics."""
        return {
            "jobs_published": self._jobs_published,
            "files_skipped": self._files_skipped,
            "directories_watched": len(self._directories),
        }


def _entries_below(root: Path) -> Iterator[os.DirEntry[str]]:
    """List everything below a folder but the folders. Links to folders are not followed.

    Raises:
        OSError: A folder vanished meanwhile. One that may not be read is left out.

    """
    waiting = [str(root)]
    while waiting:
        try:
            with os.scandir(waiting.pop()) as found:
                entries = list(found)
        except PermissionError:
            continue
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                waiting.append(entry.path)
            else:
                yield entry


def _state_of(file: Path | os.DirEntry[str]) -> FileState | None:
    """Return size and time of a file, or None for a directory or a device."""
    found = file.stat()
    return FileState(found.st_size, found.st_mtime_ns) if stat.S_ISREG(found.st_mode) else None


def _task_id(directory_key: str, file: _NewFile) -> str:
    name = f"{directory_key}|{file.path.resolve()}|{file.fingerprint}"
    return hashlib.sha256(name.encode("utf-8", "surrogateescape")).hexdigest()  # A path can have any bytes.
