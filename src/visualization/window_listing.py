"""Remembers which documents of a metric exist, so that a page that is open does not list all of them every time.

A key begins with the time of its window, so what is new is at the end. Only that part is listed again. After a longer
outage of Kafka or the storage, documents of older windows appear; they are found when everything is listed again.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from src.storage.metric_documents import is_document_key, place_in_time

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from src.storage.minio_service import MinioStorageService

NEW_FOR_SECONDS = 1800  # Windows that began since then are listed every time.
ALL_AGAIN_SECONDS = 300.0
_MOST_REMEMBERED = 200_000
_KEPT = ("key", "etag", "metadata")


@dataclass
class _Known:
    """The documents of one metric behind a key, in the order of their keys."""

    since: str = ""
    listed_at: float | None = None
    documents: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)


class WindowListing:
    """Lists the documents of metrics. Keep one for as long as the program runs."""

    def __init__(self, storage: MinioStorageService, clock: Callable[[], float]) -> None:
        self._storage = storage
        self._clock = clock
        self._known: dict[tuple[str, str], _Known] = {}
        self._lock = threading.Lock()

    def between(self, bucket: str, prefix: str, start: str, until: str | None = None) -> list[dict[str, Any]]:
        """Return key, etag and metadata of the documents of a metric behind one key and before another."""
        known = self._place(bucket, prefix)
        with known.lock:  # Requests that arrive together list once.
            now = self._clock()
            if known.listed_at is None or now - known.listed_at >= ALL_AGAIN_SECONDS:
                known.documents = list(self._list(bucket, prefix, start))
                known.since, known.listed_at = start, now
            else:
                if until is None:
                    self._list_new(bucket, prefix, known, now)
                if start < known.since:
                    known.documents = [*self._list(bucket, prefix, start, known.since), *known.documents]
                    known.since = start
            return [one for one in known.documents if one["key"] > start and (until is None or one["key"] < until)]

    def _place(self, bucket: str, prefix: str) -> _Known:
        with self._lock:
            if sum(len(known.documents) for known in self._known.values()) > _MOST_REMEMBERED:
                self._known.clear()
            return self._known.setdefault((bucket, prefix), _Known())

    def _list_new(self, bucket: str, prefix: str, known: _Known, now: float) -> None:
        behind = max(known.since, f"{prefix}{place_in_time(now - NEW_FOR_SECONDS)}")
        new = list(self._list(bucket, prefix, behind))
        known.documents = [*(one for one in known.documents if one["key"] <= behind), *new]

    def _list(self, bucket: str, prefix: str, behind: str, up_to: str | None = None) -> Iterator[dict[str, Any]]:
        for found in self._storage.iter_objects(bucket, prefix, start_after=behind, with_metadata=True):
            if up_to is not None and found["key"] > up_to:
                return
            if is_document_key(found["key"]):
                yield {name: found.get(name) for name in _KEPT}
