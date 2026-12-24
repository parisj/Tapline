"""Old objects get readable keys, and nothing is lost or ignored on the way."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest

from src.storage import migration
from src.storage.metric_documents import Metric, document_key, is_document_key
from src.storage.migration import has_older_results, migrate
from tools.demo import DemoStorage


class Storage(DemoStorage):
    """The storage of the demo, which can also be written to and fail."""

    def __init__(self) -> None:
        super().__init__(reachable=True)
        self.writes_left = 1_000_000
        self.listings = 0

    def store_with_key(
        self, data: bytes, bucket: str, key: str, *, mime: str, metadata: dict[str, str] | None = None
    ) -> None:
        if self.writes_left == 0:
            msg = "storage away"
            raise RuntimeError(msg)
        self.writes_left -= 1
        self.put(bucket, key, data, mime, 0, **(metadata or {}))

    def object_exists(self, bucket: str, key: str) -> bool:
        return (bucket, key) in self._objects

    def remove(self, bucket: str, key: str) -> None:
        self._objects.pop((bucket, key), None)

    def iter_objects(self, *args: Any, **kwargs: Any) -> Any:
        self.listings += 1
        return super().iter_objects(*args, **kwargs)

    def keys(self, bucket: str) -> list[str]:
        return [key for name, key in self._objects if name == bucket]

    def values(self, bucket: str) -> list[float]:
        new = [json.loads(self._objects[bucket, key].data) for key in self.keys(bucket) if is_document_key(key)]
        return sorted(value for document in new for value in document["values"])

    def put_old(self, bucket: str, content: object) -> str:
        data = json.dumps(content).encode()
        digest = hashlib.sha256(data).hexdigest()
        key = f"{digest[:2]}/{digest[2:4]}/{digest}"
        self.put(bucket, key, data, "application/json", 0)
        return key


def _document(value: float, metric: str = "m") -> dict[str, Any]:
    names = {"processor_name": "p", "processor_version": "1", "metric_name": metric}
    return {**names, "window_start_unix": 60, "window_end_unix": 120, "values": [value], "summary": {"count": 1}}


@pytest.fixture
def storage() -> Storage:
    storage = Storage()
    for i in range(30):
        storage.put_old("aggregates", _document(float(i)))
        storage.put_old("metric-values", _document(float(i)))
    return storage


VALUES = [float(i) for i in range(30)]


def test_old_objects_are_copied_and_stay(storage: Storage) -> None:
    said: list[str] = []
    assert has_older_results(storage) is True

    migrate(storage, delete_old=False, say=said.append)

    assert storage.values("aggregates") == storage.values("metric-values") == VALUES
    assert len(storage.keys("aggregates")) == 30 + 30 + 1
    assert has_older_results(storage) is False
    assert any("30 copied, 0 had a copy already" in line and "--delete-old" in line for line in said)


def test_a_copy_lists_like_a_new_document(storage: Storage) -> None:
    migrate(storage, delete_old=False, say=lambda _: None)

    [first, *_] = storage.iter_objects("aggregates", "p/1/m/", with_metadata=True)
    assert json.loads(first["metadata"]["x-amz-meta-facts"])["summary"] == {"count": 1}


def test_it_can_be_repeated(storage: Storage) -> None:
    said: list[str] = []
    migrate(storage, delete_old=False, say=lambda _: None)
    before = dict(storage._objects)

    migrate(storage, delete_old=False, say=said.append)

    assert storage._objects.keys() == before.keys()
    assert any("0 copied, 30 had a copy already" in line for line in said)


def test_it_can_be_interrupted(storage: Storage) -> None:
    storage.writes_left = 11
    with pytest.raises(RuntimeError):
        migrate(storage, delete_old=True, say=lambda _: None)
    assert has_older_results(storage) is True

    storage.writes_left = 1_000_000
    migrate(storage, delete_old=True, say=lambda _: None)

    assert storage.values("aggregates") == storage.values("metric-values") == VALUES
    assert has_older_results(storage) is False


def test_old_objects_are_deleted_only_when_asked_and_only_with_a_copy(storage: Storage) -> None:
    migrate(storage, delete_old=False, say=lambda _: None)
    migrate(storage, delete_old=True, say=lambda _: None)

    assert all(is_document_key(key) for bucket in migration.BUCKETS for key in storage.keys(bucket))
    assert storage.values("aggregates") == VALUES


def test_an_object_whose_copy_differs_is_not_deleted(storage: Storage) -> None:
    migrate(storage, delete_old=False, say=lambda _: None)
    copy = next(key for key in storage.keys("aggregates") if is_document_key(key))
    storage._objects["aggregates", copy].data = b"damaged"

    with pytest.raises(RuntimeError, match="is not a copy of"):
        migrate(storage, delete_old=True, say=lambda _: None)

    assert any(json.loads(copy.data)["values"] for copy in storage._objects.values() if copy.data != b"damaged")


@pytest.mark.parametrize(
    "content", [[], {"a": 1}, {**_document(1), "metric_name": None}, _document(1) | {"window_start_unix": "x"}]
)
def test_what_is_no_document_is_left_and_reported(content: object) -> None:
    storage = Storage()
    key = storage.put_old("aggregates", content)
    said: list[str] = []

    migrate(storage, delete_old=True, say=said.append)

    assert key in storage.keys("aggregates")
    assert any("1 left alone" in line for line in said)
    assert has_older_results(storage) is False


def test_old_objects_that_come_after_a_complete_migration_are_noticed(storage: Storage) -> None:
    migrate(storage, delete_old=True, say=lambda _: None)

    storage.put_old("aggregates", _document(99.0))

    assert has_older_results(storage) is True


def test_a_processor_named_like_an_old_folder_is_not_old() -> None:
    storage = Storage()
    storage.put("aggregates", document_key(Metric("ab", "10", "cd"), 0, ""), b"{}", "application/json", 0)
    assert has_older_results(storage) is False

    storage.put("aggregates", "ab/ce/ab" + "0" * 62, b"{}", "application/json", 0)
    assert has_older_results(storage) is True


def test_looking_for_old_objects_is_cheap(storage: Storage) -> None:
    migrate(storage, delete_old=False, say=lambda _: None)
    storage.listings = 0

    has_older_results(storage)

    assert storage.listings == len(migration.BUCKETS)


def test_the_command_says_that_it_is_not_finished(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    storage = Storage()
    storage.put_old("aggregates", _document(1.0))
    storage.writes_left = 0
    monkeypatch.setenv("MINIO_ACCESS_KEY", "k")
    monkeypatch.setenv("MINIO_SECRET_KEY", "s")
    monkeypatch.setattr(migration, "MinioStorageService", lambda _config: storage)

    assert migration.main([]) == 1
    assert "Not finished: storage away" in capsys.readouterr().err

    storage.writes_left = 10
    assert migration.main([]) == 0
    assert "1 copied" in capsys.readouterr().out
