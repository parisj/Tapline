"""The stored history: what is recorded, and that every change of it is noticed."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from src.audit import check as check_module
from src.audit import log as log_module
from src.audit.chain import Entry, Kind
from src.audit.check import LogCheck, Result
from src.audit.log import HEAD_KEY, AuditLog, part_key
from src.domain.events import EventEnvelope, EventType, compute_content_hash
from src.storage.minio_service import ConflictError
from tools.demo import DemoStorage

SOURCES = ("inbox", "camera")
BUCKET = "audit"


def event(number: int, source: str = "inbox") -> str:
    return EventEnvelope.create(EventType.TASK_CREATED, source, {"task_id": f"t-{number}"}).to_json()


def old_event(number: int) -> str:
    """As version 0.1.0 wrote it: the hash covers the payload only."""
    data = json.loads(event(number))
    del data["hash_version"]
    return json.dumps({**data, "content_hash": compute_content_hash(data["payload"])})


@pytest.fixture(autouse=True)
def _small_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(log_module, "PART_ENTRIES", 4)


@pytest.fixture
def storage() -> DemoStorage:
    return DemoStorage(reachable=True)


def record(storage: DemoStorage, count: int, start: int = 0) -> AuditLog:
    log = AuditLog.open(storage)
    for i in range(start, start + count):
        log.add(0, i, event(i, SOURCES[i % 2]).encode())
    log.save()
    return log


def verify(storage: DemoStorage) -> Result:
    return LogCheck(storage).run()


def change(storage: DemoStorage, key: str, edit: Callable[[Any], Any]) -> None:
    """Do what someone with access to the storage could do."""
    document = json.loads(storage.retrieve_by_key(BUCKET, key))
    edit(document)
    storage.put(BUCKET, key, json.dumps(document).encode(), "application/json", 0)


def remove(storage: DemoStorage, key: str) -> None:
    del storage._objects[BUCKET, key]


def parts(storage: DemoStorage) -> list[str]:
    return sorted(item["key"] for item in storage.list_objects(BUCKET, prefix="parts/"))


class TestRecording:
    def test_what_is_recorded_is_valid_in_parts_of_limited_size(self, storage: DemoStorage) -> None:
        record(storage, 10)

        assert parts(storage) == [part_key(1), part_key(5), part_key(9)]
        result = verify(storage)
        assert (result.status, result.events, result.problems) == ("valid", 10, [])

    def test_after_a_restart_the_same_chain_goes_on(self, storage: DemoStorage) -> None:
        record(storage, 6)
        log = AuditLog.open(storage)
        assert log.positions[0].offset == 5

        for i in range(6, 9):
            log.add(0, i, event(i).encode())
        log.save()

        assert parts(storage) == [part_key(1), part_key(5), part_key(9)]
        assert (verify(storage).status, verify(storage).events) == ("valid", 9)

    @pytest.mark.parametrize("before", [0, 2, 4])  # the part is a new one, has grown, or is the next one
    def test_a_crash_between_the_part_and_the_head_is_no_damage(self, storage: DemoStorage, before: int) -> None:
        record(storage, before)
        head = storage.retrieve_by_key(BUCKET, HEAD_KEY)
        record(storage, 2, start=before)
        storage.put(BUCKET, HEAD_KEY, head, "application/json", 0)

        assert verify(storage).status == "valid"
        record(storage, 2, start=before + 2)
        assert (verify(storage).status, verify(storage).events) == ("valid", before + 4)

    def test_two_writers_cannot_both_continue_the_chain(self, storage: DemoStorage) -> None:
        record(storage, 2)
        first, second = AuditLog.open(storage), AuditLog.open(storage)
        first.add(0, 2, event(2).encode())
        second.add(0, 2, event(2).encode())
        first.save()

        with pytest.raises(ConflictError):
            second.save()

        assert (verify(storage).status, verify(storage).events) == ("valid", 3)

    def test_nothing_stored_is_no_history(self, storage: DemoStorage) -> None:
        assert verify(storage).status == "no_events"
        AuditLog.open(storage)
        assert verify(storage).status == "no_events"

    def test_missing_events_are_said(self, storage: DemoStorage) -> None:
        log = record(storage, 2)
        log.note(Kind.MISSING, 0, "Kafka had deleted 7 events", missing=7)
        log.add(0, 9, event(9).encode())
        log.save()

        result = verify(storage)
        assert (result.status, result.missing_events, result.events) == ("incomplete", 7, 3)


FIELDS = {
    "event_id": "x",
    "event_type": "TASK_FAILED",
    "source_id": "other",
    "timestamp": "2020-01-01T00:00:00+00:00",
    "payload": {"task_id": "other"},
    "prev_hash": "x",
    "signature": "x",
    "hash_version": 1,
    "content_hash": "x",
    "added": 1,
}


class TestTampering:
    def test_every_field_is_tried(self) -> None:
        assert json.loads(event(1)).keys() | {"added"} == FIELDS.keys()

    @pytest.mark.parametrize("field", FIELDS)
    @pytest.mark.parametrize("sequence", [1, 6, 10])
    def test_changing_any_field_of_an_event_is_noticed(self, storage: DemoStorage, field: str, sequence: int) -> None:
        record(storage, 10)
        first = (sequence - 1) // 4 * 4 + 1

        def edit(document: Any) -> None:
            entry = document["entries"][sequence - first]
            entry["content"] = json.dumps({**json.loads(entry["content"]), field: FIELDS[field]})

        change(storage, part_key(first), edit)

        result = verify(storage)
        assert (result.status, result.problems) == ("invalid", [f"Entry {sequence} was changed"])

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("sequence", 7),
            ("previous", None),
            ("offset", 3),
            ("partition", 1),
            ("kind", "missing"),
            ("missing", 5),
            ("hash", "x"),
            ("added", 1),
        ],
    )
    def test_so_is_changing_what_surrounds_it(self, storage: DemoStorage, field: str, value: object) -> None:
        record(storage, 10)
        change(storage, part_key(5), lambda document: document["entries"][1].update({field: value}))

        assert verify(storage).status == "invalid"

    def test_an_event_changed_before_it_was_stored_is_noticed(self, storage: DemoStorage) -> None:
        """The hash of the entry is right then, the one of the event is not."""
        log = AuditLog.open(storage)
        log.add(0, 0, json.dumps({**json.loads(event(0)), "source_id": "other"}).encode())
        log.save()

        [problem] = verify(storage).problems
        assert "Entry 1 " in problem

    def test_what_is_no_event_is_kept_and_said(self, storage: DemoStorage) -> None:
        log = AuditLog.open(storage)
        for offset, value in enumerate([b"\xff\x00", b"[1]", b"{}", None, b"[" * 100_000]):
            log.add(0, offset, value)
        log.save()

        assert AuditLog.open(storage).positions[0].offset == 4
        assert len(verify(storage).problems) == 5

    @pytest.mark.parametrize("sequence", [1, 6, 10])
    def test_removing_an_event_is_noticed_also_the_first_and_the_last(
        self, storage: DemoStorage, sequence: int
    ) -> None:
        record(storage, 10)
        first = (sequence - 1) // 4 * 4 + 1
        change(storage, part_key(first), lambda document: document["entries"].pop(sequence - first))

        assert verify(storage).status == "invalid"

    @pytest.mark.parametrize("first", [1, 5, 9])
    def test_so_is_removing_a_whole_object(self, storage: DemoStorage, first: int) -> None:
        record(storage, 10)
        remove(storage, part_key(first))

        result = verify(storage)
        assert result.status == "invalid"
        what = {1: "Entries 1 to 4 are missing", 5: "Entries 5 to 8 are missing"}
        assert result.problems == [what.get(first, "The newest ones, entries 9 to 10, are missing")]

    def test_so_is_removing_the_record_of_the_end(self, storage: DemoStorage) -> None:
        record(storage, 10)
        remove(storage, HEAD_KEY)

        assert verify(storage).status == "invalid"

    def test_one_missing_event_is_named_as_one(self, storage: DemoStorage) -> None:
        record(storage, 3)
        change(storage, part_key(1), lambda document: document["entries"].pop())

        assert verify(storage).problems == ["The newest one, entry 3, is missing"]

    def test_exchanging_two_events_is_noticed(self, storage: DemoStorage) -> None:
        record(storage, 3)
        change(storage, part_key(1), lambda document: document["entries"].reverse())

        assert verify(storage).status == "invalid"

    def test_a_last_event_that_was_replaced_with_its_hash_is_noticed(self, storage: DemoStorage) -> None:
        record(storage, 3)

        def edit(document: Any) -> None:
            last = Entry.from_dict(document["entries"][-1])
            document["entries"][-1] = Entry.create(
                last.sequence, last.previous, Kind.EVENT, 0, last.offset, event(99)
            ).to_dict()

        change(storage, part_key(1), edit)

        assert verify(storage).status == "invalid"

    @pytest.mark.parametrize("content", [b"", b"{", b"[]", b'{"entries": 3}', b'{"entries": [{}]}', b'{"entries": []}'])
    def test_an_object_that_cannot_be_read_is_damage(self, storage: DemoStorage, content: bytes) -> None:
        record(storage, 10)
        storage.put(BUCKET, part_key(5), content, "application/json", 0)

        assert verify(storage).status == "invalid"

    @pytest.mark.parametrize("damage", ["last event", "last object", "head", "unreadable", "head unreadable", "all"])
    def test_going_on_after_damage_does_not_hide_it(self, storage: DemoStorage, damage: str) -> None:
        record(storage, 10)
        if damage == "last event":
            change(storage, part_key(9), lambda document: document["entries"].pop())
        elif damage == "last object":
            remove(storage, part_key(9))
        elif damage == "head":
            remove(storage, HEAD_KEY)
        elif damage == "unreadable":
            storage.put(BUCKET, part_key(9), b"{", "application/json", 0)
        elif damage == "head unreadable":
            storage.put(BUCKET, HEAD_KEY, b"{", "application/json", 0)
        else:
            for key in parts(storage):
                remove(storage, key)

        for start in (10, 20, 30):
            log = AuditLog.open(storage)
            log.add(0, start, event(start).encode())
            log.save()

        result = verify(storage)
        assert result.status == "invalid"
        assert sum("did not match" in problem for problem in result.problems) == 1  # said once, not at every start


class TestOldEvents:
    def test_they_are_counted_and_do_not_look_forged(self, storage: DemoStorage) -> None:
        log = AuditLog.open(storage)
        log.add(0, 0, old_event(0).encode())
        log.add(0, 1, old_event(1).encode())
        log.add(0, 2, event(2).encode())
        log.save()

        result = verify(storage)
        assert (result.status, result.events, result.old_events) == ("valid", 3, 2)

    def test_changing_one_after_it_was_stored_is_noticed_in_every_field(self, storage: DemoStorage) -> None:
        log = AuditLog.open(storage)
        log.add(0, 0, old_event(0).encode())
        log.save()

        def edit(document: Any) -> None:
            entry = document["entries"][0]
            entry["content"] = json.dumps({**json.loads(entry["content"]), "source_id": "other"})

        change(storage, part_key(1), edit)

        assert verify(storage).status == "invalid"

    def test_a_new_event_is_not_accepted_with_the_old_hash_and_the_new_version(self, storage: DemoStorage) -> None:
        log = AuditLog.open(storage)
        data = json.loads(event(0))
        log.add(0, 0, json.dumps({**data, "content_hash": compute_content_hash(data["payload"])}).encode())
        log.save()

        assert verify(storage).status == "invalid"


class CountingStorage(DemoStorage):
    def __init__(self) -> None:
        super().__init__(reachable=True)
        self.read: list[str] = []

    def retrieve_with_etag(self, bucket: str, key: str) -> tuple[bytes, str]:
        self.read.append(key)
        return super().retrieve_with_etag(bucket, key)


class TestCheckingAgain:
    """The page asks every 30 seconds, and a log can be large."""

    def test_only_what_is_new_or_changed_is_read_again(self) -> None:
        storage = CountingStorage()
        log = record(storage, 10)
        check = LogCheck(storage)
        assert check.run().status == "valid"

        storage.read.clear()
        assert check.run().status == "valid"
        assert storage.read == [HEAD_KEY]

        log.add(0, 10, event(10).encode())
        log.save()
        storage.read.clear()
        assert check.run().events == 11
        assert storage.read == [HEAD_KEY, part_key(9)]

        change(storage, part_key(1), lambda document: document["entries"][1].update(offset=9))
        assert check.run().status == "invalid"

    def test_a_large_log_is_checked_in_steps_and_not_called_valid_before(self, monkeypatch) -> None:
        now = iter(range(0, 10_000, 2))  # seconds: every look at the clock takes two
        monkeypatch.setattr(check_module, "STEP_SECONDS", 3.0)
        storage = CountingStorage()
        record(storage, 40)
        check = LogCheck(storage, clock=lambda: float(next(now)))

        results = [check.run() for _ in range(10)]

        assert results[0].status == "checking"
        assert 0 < results[0].events < results[1].events
        assert (results[-1].status, results[-1].events, results[-1].waiting) == ("valid", 40, 0)

    def test_damage_is_said_before_everything_is_checked(self, monkeypatch) -> None:
        now = iter(range(0, 10_000, 2))
        monkeypatch.setattr(check_module, "STEP_SECONDS", 3.0)
        storage = DemoStorage(reachable=True)
        record(storage, 40)
        change(storage, part_key(1), lambda document: document["entries"].pop(0))

        assert LogCheck(storage, clock=lambda: float(next(now))).run().status == "invalid"

    def test_old_parts_are_read_again_after_a_day(self) -> None:
        now = [0.0]
        storage = CountingStorage()
        record(storage, 10)
        check = LogCheck(storage, clock=lambda: now[0])
        check.run()
        now[0] = 25 * 3600.0
        storage.read.clear()

        assert check.run().status == "valid"
        assert len(storage.read) == 4

    @pytest.mark.parametrize("what", ["shorter", "other events", "nothing"])
    def test_whoever_rewrites_everything_is_noticed_by_a_dashboard_that_has_seen_the_log(
        self, storage: DemoStorage, what: str
    ) -> None:
        """Hashes alone cannot show this: everything fits again."""
        record(storage, 10)
        check = LogCheck(storage)
        assert check.run().status == "valid"
        storage._objects.clear()
        if what != "nothing":
            record(storage, 6 if what == "shorter" else 10)  # new events, with ids of their own
            assert verify(storage).status == "valid"

        assert check.run().status == "invalid"
        assert check.run().status == "invalid"  # and not forgotten


def test_the_newest_event_says_until_when_the_log_goes(storage: DemoStorage) -> None:
    log = AuditLog.open(storage)
    data = json.loads(event(0))
    log.add(0, 0, json.dumps(data).encode())
    log.save()

    assert verify(storage).newest_at == data["timestamp"]
