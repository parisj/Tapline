"""Which files came, how each one ended, and why, read from the stored history of events (``src/audit``).

A file that failed leaves nothing else in the storage, so its name and reason are only here. The history is long and
grows at its end. Only its newest objects are read, each one once per version, and an answer that does not reach back to
the first file says so.
"""

from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePath
from typing import TYPE_CHECKING, Any

from src.audit.chain import Kind
from src.audit.log import BUCKET, DamagedError, list_parts, read_part
from src.domain.events import EventEnvelope, EventType
from src.domain.tasks import Task
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from src.storage.minio_service import MinioStorageService

logger = get_logger(__name__)

STATES = ("waiting", "running", "done", "failed")
MOST_PARTS = 24  # of 500 events each, about 2000 files
_READERS = 8
_FRESH_SECONDS = 2.0  # Several parts of a page ask at the same time.
_ENDS = {EventType.TASK_COMPLETED: "done", EventType.TASK_FAILED: "failed"}
_ABOUT_FILES = {EventType.TASK_CREATED, EventType.TASK_STARTED, EventType.ARTIFACT_STORED, *_ENDS}


@dataclass(frozen=True)
class Found:
    """The files that were asked for, the newest first. complete: whether none can be missing."""

    files: list[dict[str, Any]]
    complete: bool


class FileHistory:
    """Answers questions about single files. Keep one for as long as the program runs."""

    def __init__(
        self,
        storage: MinioStorageService,
        processors: Mapping[str, str],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """``processors`` names the processor of every folder, for files nobody has begun with."""
        self._storage = storage
        self._processors = processors
        self._clock = clock
        self._lock = threading.Lock()
        self._parts: dict[str, tuple[str, list[EventEnvelope]]] = {}  # version and events, by key
        self._files: list[dict[str, Any]] = []
        self._complete = True
        self._read_at: float | None = None

    def find(
        self,
        *,
        processor: str | None = None,
        folder: str | None = None,
        state: str | None = None,
        text: str = "",
        since: float | None = None,
        until: float | None = None,
        limit: int = 50,
    ) -> Found:
        """Return the newest files that fit. A time range is without its start and with its end, like a bar is."""
        files, complete = self._all()
        # Everything after the oldest file that was read is known.
        complete = complete or bool(since is not None and files and files[-1]["at_unix"] <= since)
        wanted = text.casefold()
        found = []
        for file in files:
            if processor and file["processor_name"] != processor:
                continue
            if folder and file["folder"] != folder:
                continue
            if state and file["state"] != state:
                continue
            if wanted and wanted not in (file["name"] or "").casefold():
                continue
            if (since is not None and file["at_unix"] <= since) or (until is not None and file["at_unix"] > until):
                continue
            found.append(_shown(file))
            if len(found) == limit:
                break
        return Found(found, complete)

    def latest(self) -> Found:
        """Return the newest file of every processor."""
        files, complete = self._all()
        newest: dict[str, dict[str, Any]] = {}
        for file in files:
            if file["processor_name"]:
                newest.setdefault(file["processor_name"], file)
        return Found([_shown(file) for file in newest.values()], complete)

    def newest_by_folder(self) -> dict[str, dict[str, Any]]:
        """Return the newest finished file of every folder, for the folders that have one."""
        newest: dict[str, dict[str, Any]] = {}
        for file in self._all()[0]:
            if file["folder"] and file["state"] == "done":
                newest.setdefault(file["folder"], file)
        return {folder: _shown(file) for folder, file in newest.items()}

    def get(self, task_id: str) -> dict[str, Any] | None:
        """Return one file, or None when it is not among those that were read."""
        file = self._known(task_id)
        return _shown(file) if file else None

    def task(self, task_id: str) -> Task | None:
        """Return what the workers were asked to do, or None when that is not known. Who sees it learns the path."""
        file = self._known(task_id)
        return file["task"] if file else None

    def _known(self, task_id: str) -> dict[str, Any] | None:
        return next((file for file in self._all()[0] if file["task_id"] == task_id), None)

    def _all(self) -> tuple[list[dict[str, Any]], bool]:
        with self._lock:  # Requests that arrive together must not all read everything.
            now = self._clock()
            if self._read_at is None or now - self._read_at >= _FRESH_SECONDS:
                self._read()
                self._read_at = now
            return self._files, self._complete

    def _read(self) -> None:
        listed = list_parts(self._storage)
        newest = dict(list(listed.items())[-MOST_PARTS:])
        changed = [key for key, etag in newest.items() if key not in self._parts or self._parts[key][0] != etag]
        with ThreadPoolExecutor(_READERS) as pool:
            read = dict(zip(changed, pool.map(self._events, changed), strict=True))
        parts = {key: found for key in newest if (found := read[key] if key in read else self._parts.get(key))}
        if parts != self._parts or not self._files:
            self._files = self._put_together([event for _, events in parts.values() for event in events])
        self._parts = parts
        self._complete = len(parts) == len(listed)

    def _events(self, key: str) -> tuple[str, list[EventEnvelope]] | None:
        try:
            part = read_part(self._storage, key)
        except (DamagedError, FileNotFoundError):  # The page Security says what is wrong with it.
            logger.warning("%s/%s cannot be read, so files are missing in the list", BUCKET, key)
            return None
        events = (_event(entry.content) for entry in part.entries if entry.kind == Kind.EVENT)
        return part.etag, [event for event in events if event is not None]

    def _put_together(self, events: list[EventEnvelope]) -> list[dict[str, Any]]:
        """Make one entry per file from its events, which are in the order they happened. The newest file is first."""
        by_task: dict[str, list[EventEnvelope]] = defaultdict(list)
        for event in events:
            task = event.payload.get("task_id") or event.payload.get("source_task_id")
            if isinstance(task, str):
                by_task[task].append(event)
        files = [self._file(task, own) for task, own in by_task.items()]
        return sorted(files, key=lambda file: file["at_unix"], reverse=True)

    def _file(self, task: str, events: list[EventEnvelope]) -> dict[str, Any]:
        file: dict[str, Any] = {
            "task_id": task,
            "name": None,
            "folder": None,
            "processor_name": None,
            "processor_version": None,
            "state": "waiting",
            "duration_ms": None,
            "error": None,
            "error_type": None,
            "artifacts": [],
            "task": None,
        }
        logical = {stored: name for name, stored in self._storage.buckets.items()}
        for event in events:
            said = event.payload
            if event.event_type == EventType.ARTIFACT_STORED:
                kept = {name: said.get(name) for name in ("key", "size", "mime")}
                bucket = str(said.get("bucket"))
                file["artifacts"].append({"bucket": logical.get(bucket, bucket), **kept})
                continue
            if event.event_type == EventType.TASK_CREATED:
                file["task"] = known = _task(task, event)
                file["name"] = PurePath(known.path).name or None
                file["folder"] = known.directory_key
                file["processor_name"] = file["processor_name"] or self._processors.get(known.directory_key)
            for name in ("processor_name", "processor_version"):
                file[name] = said.get(name) or file[name]
            if event.event_type == EventType.TASK_STARTED:
                file["state"] = "running"
            if event.event_type in _ENDS:
                file["state"] = _ENDS[event.event_type]
                file.update({name: said.get(name) for name in ("duration_ms", "error", "error_type")})
            file["at_unix"] = event.timestamp.timestamp()
        if file["error"] and file["name"]:
            file["error"] = str(file["error"]).replace(file["task"].path, file["name"])
        file.setdefault("at_unix", events[0].timestamp.timestamp())
        return file


def _event(content: str) -> EventEnvelope | None:
    """Read an event about a file. Anything else is None; whether that is a problem is for the check to say."""
    try:
        event = EventEnvelope.from_dict(json.loads(content))
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    return event if event.event_type in _ABOUT_FILES and isinstance(event.payload, dict) else None


def _task(task_id: str, event: EventEnvelope) -> Task:
    said = event.payload
    return Task(
        task_id=task_id,
        directory_key=str(said.get("directory_key")),
        path=str(said.get("path") or ""),
        fingerprint=str(said.get("fingerprint")),
        created_at_unix=event.timestamp.timestamp(),
        file_hash=said.get("file_hash"),
    )


def _shown(file: dict[str, Any]) -> dict[str, Any]:
    """Return a copy with the time as the other answers have it."""
    at = datetime.fromtimestamp(file["at_unix"], UTC).isoformat()
    return {**{name: value for name, value in file.items() if name not in {"at_unix", "task"}}, "at": at}
