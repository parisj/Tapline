"""Checks that stored files still have the content they were stored with.

A file is named after the SHA-256 hash of its content, so reading it again is enough. That is slow for many files, so it
happens in steps of a few seconds, and what was checked is remembered until the storage reports another version of the
file, or a day has passed.
"""

from __future__ import annotations

import hashlib
import heapq
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from minio.error import MinioException
from urllib3.exceptions import HTTPError

from src.audit.one_at_a_time import OneAtATime
from src.storage.models import ArtifactRef
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from src.storage.minio_service import MinioStorageService

logger = get_logger(__name__)

BUCKETS = ("artifacts", "inputs")
STEP_SECONDS = 4.0
PIECE_BYTES = 4 * 1024 * 1024  # what is in memory of a file, however large it is
MOST_FILES = 100_000  # what is remembered; more files are counted, and wait
_AGAIN_AFTER_SECONDS = 24 * 3600.0
_MOST_PROBLEMS = 20
_LONG_AGO = datetime.fromtimestamp(0, UTC)  # for a file whose time the storage does not say
_NAME = re.compile(r"(?:[0-9a-f]{2}/)*([0-9a-f]{64})")
_UNREADABLE = (MinioException, HTTPError, OSError, RuntimeError)

_RECENT = 25

_File = tuple[str, str]  # bucket, as the code calls it, and key


@dataclass(frozen=True)
class _Listed:
    """What the storage says about a file without reading it."""

    etag: str
    size: int
    stored_at: datetime


@dataclass(frozen=True)
class _Checked:
    etag: str
    at: float
    problem: str | None


@dataclass
class _Reading:
    """A file of which a part was read. The next request goes on there."""

    file: _File
    etag: str
    read: int = 0
    hash: Any = field(default_factory=hashlib.sha256)


@dataclass(frozen=True)
class FilesResult:
    """What is known about the files.

    status: valid, invalid, checking (no damage was found yet, and not everything is checked) or no_files
    """

    status: str
    files: int
    checked: int
    bytes: int
    waiting: int
    oldest_check_at: str | None
    newest_check_at: str | None
    problems: list[dict[str, str | None]]
    recent: list[dict[str, Any]]  # the newest results, whether they are checked or not


class FileCheck:
    """Knows which files were checked. Keep one for as long as the program runs."""

    def __init__(self, storage: MinioStorageService, clock: Callable[[], float] = time.time) -> None:
        self._storage = storage
        self._clock = clock
        self._checked: dict[_File, _Checked] = {}
        self._failed: dict[_File, str] = {}  # could not be read, so nothing is known about the content
        self._reading: _Reading | None = None
        self._labels: dict[tuple[_File, str], dict[str, str | None]] = {}  # of the recent files
        self._guard: OneAtATime[FilesResult] = OneAtATime()

    def run(self) -> FilesResult:
        """Check for a few seconds at most, or return the last result while another check runs.

        Raises whatever the storage raises when it does not list the files.
        """
        return self._guard.run(self._run)

    def _run(self) -> FilesResult:
        listed = {
            (bucket, item["key"]): _Listed(item["etag"], item["size"] or 0, item["last_modified"] or _LONG_AGO)
            for bucket in BUCKETS
            for item in self._storage.iter_objects(self._storage.buckets[bucket])
        }
        # A file that is gone is no finding: it may have been older than the storage keeps files.
        self._checked = {file: checked for file, checked in self._checked.items() if file in listed}
        self._failed = {file: reason for file, reason in self._failed.items() if file in listed}
        self._read(listed)
        return self._sum_up(listed)

    def _is_known(self, file: _File, etag: str) -> bool:
        return file in self._checked and self._checked[file].etag == etag

    def _read(self, listed: dict[_File, _Listed]) -> None:
        until = self._clock() + STEP_SECONDS
        new = [file for file, about in listed.items() if not self._is_known(file, about.etag)]
        # What was begun comes first, then the newest. What failed comes last, so that it does not hold up the others.
        begun = self._reading.file if self._reading else None
        new.sort(key=lambda file: listed[file].stored_at, reverse=True)
        new.sort(key=lambda file: (file != begun, file in self._failed))
        new = new[: max(0, MOST_FILES - len(self._checked))]
        long_ago = until - _AGAIN_AFTER_SECONDS
        taken = set(new)
        old = sorted(
            (file for file, checked in self._checked.items() if checked.at < long_ago and file not in taken),
            key=lambda file: self._checked[file].at,
        )
        for file in [*new, *old]:
            try:
                is_finished = self._check(file, listed[file].etag, listed[file].size, until)
            except FileNotFoundError:
                continue  # removed since the list was made
            except _UNREADABLE as error:
                logger.warning("The file %s/%s could not be checked: %s", *file, error)
                self._reading = None
                self._failed[file] = "It could not be read, so it is not checked"
                is_finished = True
            if not is_finished or self._clock() >= until:
                return

    def _check(self, file: _File, etag: str, size: int, until: float) -> bool:
        """Read a file, or go on with it. Returns False when the time was over before its end."""
        name = _NAME.fullmatch(file[1])
        if name is None or not name[1].startswith(file[1].removesuffix(name[1]).replace("/", "")):
            self._note(file, etag, "The name is not the hash of a content, so it was not stored by Tapline")
            return True
        reading = self._reading
        if reading is None or (reading.file, reading.etag) != (file, etag):
            reading = _Reading(file, etag)
        self._reading = None
        while reading.read < size:
            piece, version = self._storage.retrieve_piece(
                self._storage.buckets[file[0]], file[1], reading.read, min(PIECE_BYTES, size - reading.read)
            )
            if version != etag or not piece:
                return True  # Replaced while it was read. It is read again with its new version.
            reading.hash.update(piece)
            reading.read += len(piece)
            if reading.read < size and self._clock() >= until:
                self._reading = reading
                return False
        fits = reading.hash.hexdigest() == name[1]
        self._note(file, etag, None if fits else "The content does not fit the hash in its name")
        return True

    def _note(self, file: _File, etag: str, problem: str | None) -> None:
        self._checked[file] = _Checked(etag, self._clock(), problem)
        self._failed.pop(file, None)

    def _sum_up(self, listed: dict[_File, _Listed]) -> FilesResult:
        done = {file: self._checked[file] for file, about in listed.items() if self._is_known(file, about.etag)}
        damaged = [(file, checked.problem) for file, checked in done.items() if checked.problem]
        found = [*damaged, *self._failed.items()]
        problems = [self._describe(file, str(problem)) for file, problem in found[:_MOST_PROBLEMS]]
        if len(found) > _MOST_PROBLEMS:
            problems.append(_problem(f"And {len(found) - _MOST_PROBLEMS} more"))
        waiting = len(listed) - len(done)
        if damaged:
            status = "invalid"
        elif not listed:
            status = "no_files"
        else:
            status = "checking" if waiting or self._failed else "valid"
        times = [checked.at for checked in done.values()]
        return FilesResult(
            status=status,
            files=len(listed),
            checked=len(done),
            bytes=sum(about.size for about in listed.values()),
            waiting=waiting,
            oldest_check_at=_iso(min(times)) if times else None,
            newest_check_at=_iso(max(times)) if times else None,
            problems=problems,
            recent=self._recent(listed, done),
        )

    def _recent(self, listed: dict[_File, _Listed], done: dict[_File, _Checked]) -> list[dict[str, Any]]:
        results = (file for file in listed if file[0] == "artifacts")
        newest = heapq.nlargest(_RECENT, results, key=lambda file: listed[file].stored_at)
        labels = {file: self._labels.get((file, listed[file].etag)) or self._labels_of(file) for file in newest}
        # What the storage did not say is asked again the next time.
        self._labels = {(file, listed[file].etag): found for file, found in labels.items() if found}
        return [
            {
                **(labels[file] or _unlabelled(file)),
                "hash": name[1] if (name := _NAME.fullmatch(file[1])) else None,
                "size": listed[file].size,
                "stored_at": listed[file].stored_at.isoformat(),
                "checked_at": _iso(done[file].at) if file in done else None,
                "matches": done[file].problem is None if file in done else None,
            }
            for file in newest
        ]

    def _describe(self, file: _File, problem: str) -> dict[str, str | None]:
        labels = self._labels_of(file) or _unlabelled(file)
        return _problem(problem, **labels, bucket=file[0], key=file[1])

    def _labels_of(self, file: _File) -> dict[str, str | None] | None:
        """Say which task a file belongs to. It takes a request, so it is asked only for the few that are shown."""
        bucket, key = file
        own = ArtifactRef(key.split("/")[-1], self._storage.buckets[bucket], key, 0, datetime.now(UTC))
        try:
            info = self._storage.get_object_info(own)
        except _UNREADABLE:
            return None
        metadata = (info or {}).get("metadata") or {}
        return {
            "name": metadata.get("x-amz-meta-name") or key.split("/")[-1],
            "task_id": metadata.get("x-amz-meta-task_id"),
            "processor_name": metadata.get("x-amz-meta-processor_name"),
        }


def _unlabelled(file: _File) -> dict[str, str | None]:
    return {"name": file[1].split("/")[-1], "task_id": None, "processor_name": None}


def _problem(problem: str, **about: str | None) -> dict[str, str | None]:
    empty = dict.fromkeys(("name", "task_id", "processor_name", "bucket", "key"))
    return {**empty, **about, "problem": problem}


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).isoformat()
