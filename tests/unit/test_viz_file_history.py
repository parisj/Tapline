"""Which files came, how they ended, and why: read from the stored history of events."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from flask import Flask

from src.audit import log as log_module
from src.audit.log import AuditLog, part_key
from src.domain.events import EventEnvelope, EventType
from src.visualization.routes.files import FILES_KEY, files_bp
from src.visualization.services import file_history
from src.visualization.services.file_history import FileHistory
from tools.demo import DemoStorage

if TYPE_CHECKING:
    from flask.testing import FlaskClient

T0 = 1_760_000_000.0
PROCESSORS = {"parts": "blob_detection", "welds": "edge_detection"}


class CountingStorage(DemoStorage):
    """Counts which objects are read."""

    def __init__(self) -> None:
        super().__init__(reachable=True)
        self.read: list[str] = []

    def retrieve_with_etag(self, bucket: str, key: str) -> tuple[bytes, str]:
        self.read.append(key)
        return super().retrieve_with_etag(bucket, key)


class Pipeline:
    """Writes the events a pipeline writes."""

    def __init__(self, storage: DemoStorage) -> None:
        self.storage = storage
        self.log = AuditLog.open(storage)

    def add(self, event_type: EventType, at: float, **payload: Any) -> None:
        event = EventEnvelope.create(event_type, "source", payload, timestamp=datetime.fromtimestamp(T0 + at, UTC))
        last = self.log.positions.get(0)
        self.log.add(0, last.offset + 1 if last else 0, event.to_json().encode())

    def came(self, task: str, at: float, folder: str = "parts", path: str | None = None) -> None:
        self.add(
            EventType.TASK_CREATED, at, task_id=task, directory_key=folder, path=path or f"/data/{folder}/{task}.png"
        )

    def started(self, task: str, at: float, processor: str = "blob_detection") -> None:
        self.add(EventType.TASK_STARTED, at, task_id=task, processor_name=processor, processor_version="1.0.0")

    def done(self, task: str, at: float, folder: str = "parts", ms: float = 18.0) -> None:
        self.came(task, at - 1, folder)
        self.started(task, at - 0.5, PROCESSORS[folder])
        self.add(
            EventType.ARTIFACT_STORED,
            at,
            source_task_id=task,
            bucket="artifacts",
            key=f"ab/{task}",
            size=5,
            mime="image/png",
        )
        self.add(
            EventType.TASK_COMPLETED,
            at,
            task_id=task,
            processor_name=PROCESSORS[folder],
            processor_version="1.0.0",
            duration_ms=ms,
        )

    def failed(self, task: str, at: float, error: str, folder: str = "welds") -> None:
        self.came(task, at - 1, folder)
        self.add(
            EventType.TASK_FAILED,
            at,
            task_id=task,
            processor_name=PROCESSORS[folder],
            processor_version="1.0.0",
            error=error,
            error_type="ValueError",
        )


@pytest.fixture
def storage() -> CountingStorage:
    return CountingStorage()


@pytest.fixture
def pipeline(storage: CountingStorage) -> Pipeline:
    return Pipeline(storage)


def read(storage: DemoStorage, **choice: Any) -> list[dict[str, Any]]:
    return FileHistory(storage, PROCESSORS).find(**choice).files


def names(storage: DemoStorage, **choice: Any) -> list[str]:
    return [file["name"] for file in read(storage, **choice)]


def test_a_finished_file_has_its_name_folder_duration_and_pictures(pipeline: Pipeline) -> None:
    pipeline.done("t1", at=10, ms=18.4)
    pipeline.log.save()

    assert read(pipeline.storage) == [
        {
            "task_id": "t1",
            "name": "t1.png",
            "folder": "parts",
            "processor_name": "blob_detection",
            "processor_version": "1.0.0",
            "state": "done",
            "at": datetime.fromtimestamp(T0 + 10, UTC).isoformat(),
            "duration_ms": 18.4,
            "error": None,
            "error_type": None,
            "artifacts": [{"bucket": "artifacts", "key": "ab/t1", "size": 5, "mime": "image/png"}],
        }
    ]


def test_a_failed_file_says_why_without_repeating_where_it_is(pipeline: Pipeline) -> None:
    pipeline.failed("t1", at=10, error="Cannot decode /data/welds/t1.png")
    pipeline.log.save()

    [file] = read(pipeline.storage)

    assert (file["state"], file["error"], file["error_type"]) == ("failed", "Cannot decode t1.png", "ValueError")


def test_a_file_that_is_not_finished_is_waiting_or_running(pipeline: Pipeline) -> None:
    pipeline.came("t1", at=1)
    pipeline.came("t2", at=2)
    pipeline.started("t2", at=3)
    pipeline.log.save()

    assert [(file["name"], file["state"], file["processor_name"]) for file in read(pipeline.storage)] == [
        ("t2.png", "running", "blob_detection"),
        ("t1.png", "waiting", "blob_detection"),  # known from the folder: nobody has begun yet
    ]


def test_the_newest_file_comes_first_and_only_as_many_as_asked_for(pipeline: Pipeline) -> None:
    for i in range(5):
        pipeline.done(f"t{i}", at=i * 10)
    pipeline.log.save()

    assert names(pipeline.storage, limit=2) == ["t4.png", "t3.png"]


def test_files_can_be_chosen_by_processor_state_name_and_time(pipeline: Pipeline) -> None:
    pipeline.done("bolt_1", at=10)
    pipeline.done("Bolt_2", at=20)
    pipeline.failed("weld_1", at=30, error="No seam")
    pipeline.log.save()

    assert names(pipeline.storage, processor="edge_detection") == ["weld_1.png"]
    assert names(pipeline.storage, state="failed") == ["weld_1.png"]
    assert names(pipeline.storage, text="bolt") == ["Bolt_2.png", "bolt_1.png"]
    assert names(pipeline.storage, since=T0 + 10, until=T0 + 20) == ["Bolt_2.png"]  # after the start, up to the end


def test_a_file_whose_events_lie_in_two_objects_is_one_file(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(log_module, "PART_ENTRIES", 3)
    pipeline.done("t1", at=10)  # four events
    pipeline.log.save()

    [file] = read(pipeline.storage)

    assert (file["name"], file["state"], len(file["artifacts"])) == ("t1.png", "done", 1)


def test_only_the_newest_objects_are_read_and_it_says_so(
    pipeline: Pipeline, storage: CountingStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(log_module, "PART_ENTRIES", 4)
    monkeypatch.setattr(file_history, "MOST_PARTS", 2)
    for i in range(4):
        pipeline.done(f"t{i}", at=i * 10)
    pipeline.log.save()
    storage.read.clear()

    found = FileHistory(storage, PROCESSORS).find()

    assert [file["name"] for file in found.files] == ["t3.png", "t2.png"]
    assert found.complete is False
    assert sorted(storage.read) == [part_key(9), part_key(13)]


def test_a_time_that_was_read_whole_is_complete(pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(log_module, "PART_ENTRIES", 4)
    monkeypatch.setattr(file_history, "MOST_PARTS", 2)
    for i in range(4):
        pipeline.done(f"t{i}", at=i * 10)
    pipeline.log.save()
    history = FileHistory(pipeline.storage, PROCESSORS)

    assert history.find(since=T0 + 20).complete is True
    assert history.find(since=T0 + 19).complete is False


def test_an_object_is_read_again_only_when_it_has_grown(pipeline: Pipeline, storage: CountingStorage) -> None:
    seconds = iter(range(0, 1000, 100))
    pipeline.done("t1", at=10)
    pipeline.log.save()
    history = FileHistory(storage, PROCESSORS, clock=lambda: float(next(seconds)))
    history.find()
    storage.read.clear()

    history.find()
    assert storage.read == []

    pipeline.done("t2", at=20)
    pipeline.log.save()
    assert [file["name"] for file in history.find().files] == ["t2.png", "t1.png"]


def test_what_cannot_be_read_is_missing_and_said(pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(log_module, "PART_ENTRIES", 4)
    pipeline.done("t1", at=10)
    pipeline.done("t2", at=20)
    pipeline.log.save()
    pipeline.storage.put("audit", part_key(1), b"{", "application/json", 0)

    found = FileHistory(pipeline.storage, PROCESSORS).find()

    assert [file["name"] for file in found.files] == ["t2.png"]
    assert found.complete is False


def test_a_message_that_is_no_event_is_passed_over(pipeline: Pipeline) -> None:
    pipeline.log.add(0, 0, b"not an event")
    pipeline.log.add(0, 1, b'{"event_type": "TASK_CREATED", "payload": [], "timestamp": 3}')
    pipeline.done("t1", at=10)
    pipeline.log.save()

    assert names(pipeline.storage) == ["t1.png"]


def test_a_result_whose_beginning_is_not_known_has_no_name(pipeline: Pipeline) -> None:
    pipeline.add(EventType.TASK_COMPLETED, 5, task_id="t1", processor_name="blob_detection", duration_ms=3.0)
    pipeline.log.save()

    [file] = read(pipeline.storage)

    assert (file["name"], file["state"]) == (None, "done")


class TestRoute:
    @pytest.fixture
    def client(self, pipeline: Pipeline) -> Iterator[FlaskClient]:
        pipeline.done("bolt", at=10)
        pipeline.failed("weld", at=20, error="No seam")
        pipeline.log.save()
        app = Flask(__name__)
        app.register_blueprint(files_bp)
        app.extensions[FILES_KEY] = FileHistory(pipeline.storage, PROCESSORS)
        with app.test_client() as client:
            yield client

    def test_the_address_chooses(self, client: FlaskClient) -> None:
        answer = client.get("/api/files?state=failed&processor=edge_detection&search=WELD&limit=5").get_json()

        assert ([file["name"] for file in answer["files"]], answer["complete"]) == (["weld.png"], True)

    def test_times_are_seconds(self, client: FlaskClient) -> None:
        answer = client.get(f"/api/files?since={T0 + 5}&until={T0 + 15}").get_json()

        assert [file["name"] for file in answer["files"]] == ["bolt.png"]

    @pytest.mark.parametrize("query", ["state=odd", "limit=many", "limit=0", "since=now", "until=nan"])
    def test_a_wrong_question_is_refused(self, client: FlaskClient, query: str) -> None:
        assert client.get(f"/api/files?{query}").status_code == 400

    def test_one_file(self, client: FlaskClient) -> None:
        assert client.get("/api/files/weld").get_json()["error"] == "No seam"
        assert client.get("/api/files/other").status_code == 404

    def test_the_newest_file_of_every_processor(self, client: FlaskClient, pipeline: Pipeline) -> None:
        pipeline.done("nut", at=30)
        pipeline.log.save()

        answer = client.get("/api/files/latest").get_json()

        assert [file["name"] for file in answer["files"]] == ["nut.png", "weld.png"]
        assert answer["complete"] is True

    def test_without_the_storage_nothing_is_claimed(self) -> None:
        app = Flask(__name__)
        app.register_blueprint(files_bp)

        assert app.test_client().get("/api/files").status_code == 503
        assert app.test_client().get("/api/files/weld").status_code == 503
        assert app.test_client().get("/api/files/latest").status_code == 503

    def test_a_storage_that_does_not_answer_is_no_empty_list(self) -> None:
        app = Flask(__name__)
        app.register_blueprint(files_bp)
        app.extensions[FILES_KEY] = FileHistory(DemoStorage(reachable=False), PROCESSORS)

        assert app.test_client().get("/api/files").status_code == 503
