"""Stored files are named after their content, so anybody can check that they are still the same."""

from __future__ import annotations

import hashlib
from unittest.mock import MagicMock

import pytest

from src.audit import files as files_module
from src.audit.files import FileCheck, FilesResult
from src.storage.models import hash_to_key
from tools.demo import DemoStorage

NOW = 1_800_000_000.0


class Clock:
    def __init__(self, step: float = 0.0) -> None:
        self.now, self._step = NOW, step

    def __call__(self) -> float:
        self.now += self._step
        return self.now


class CountingStorage(DemoStorage):
    """Counts what is read, and how large the pieces are."""

    def __init__(self) -> None:
        super().__init__(reachable=True)
        self.read: list[str] = []
        self.pieces: list[tuple[int, int]] = []
        self.failing: set[str] = set()

    def retrieve_piece(self, bucket: str, key: str, offset: int, length: int) -> tuple[bytes, str]:
        self.read.append(key)
        self.pieces.append((offset, length))
        if key in self.failing:
            raise OSError
        return super().retrieve_piece(bucket, key, offset, length)


@pytest.fixture
def storage() -> CountingStorage:
    return CountingStorage()


def store(storage: DemoStorage, content: bytes, bucket: str = "artifacts") -> str:
    key = hash_to_key(hashlib.sha256(content).hexdigest())
    storage.put(bucket, key, content, "text/plain", NOW, task_id="t-1", processor_name="probe", name="r.txt")
    return key


def damage(storage: DemoStorage, key: str, bucket: str = "artifacts") -> None:
    storage.put(bucket, key, b"changed", "text/plain", NOW, task_id="t-1", processor_name="probe", name="r.txt")


def check(storage: DemoStorage) -> FilesResult:
    return FileCheck(storage, clock=Clock()).run()


def test_files_that_fit_their_names_are_valid(storage: CountingStorage) -> None:
    store(storage, b"one")
    store(storage, b"three", bucket="inputs")

    result = check(storage)
    assert (result.status, result.files, result.checked, result.bytes, result.waiting) == ("valid", 2, 2, 8, 0)
    assert result.oldest_check_at == result.newest_check_at == "2027-01-15T08:00:00+00:00"


def test_nothing_stored_is_not_called_valid(storage: CountingStorage) -> None:
    result = check(storage)
    assert (result.status, result.files, result.oldest_check_at) == ("no_files", 0, None)


@pytest.mark.parametrize("bucket", ["artifacts", "inputs"])
def test_a_changed_file_is_named_with_its_task(storage: CountingStorage, bucket: str) -> None:
    store(storage, b"one")
    key = store(storage, b"two", bucket=bucket)
    damage(storage, key, bucket=bucket)

    result = check(storage)
    assert result.status == "invalid"
    assert result.problems == [
        {
            "name": "r.txt",
            "task_id": "t-1",
            "processor_name": "probe",
            "bucket": bucket,
            "key": key,
            "problem": "The content does not fit the hash in its name",
        }
    ]


def test_a_file_with_a_name_that_is_no_hash_cannot_be_checked_and_is_said(storage: CountingStorage) -> None:
    storage.put("artifacts", "notes/readme.txt", b"x", "text/plain", NOW)

    [problem] = check(storage).problems
    assert problem["problem"] == "The name is not the hash of a content, so it was not stored by Tapline"


def test_a_file_moved_to_the_folder_of_another_is_said(storage: CountingStorage) -> None:
    key = store(storage, b"one")
    storage.put("artifacts", f"00/00/{key.split('/')[-1]}", b"one", "text/plain", NOW)

    assert check(storage).status == "invalid"


def test_one_file_that_cannot_be_read_does_not_stop_the_others(storage: CountingStorage) -> None:
    keys = [store(storage, content) for content in (b"one", b"two", b"three")]
    storage.failing = {keys[0]}
    look = FileCheck(storage, clock=Clock())

    result = look.run()
    assert (result.status, result.checked, result.waiting) == ("checking", 2, 1)  # unknown, and not damage
    assert [problem["problem"] for problem in result.problems] == ["It could not be read, so it is not checked"]

    storage.failing = set()
    assert look.run().status == "valid"


def test_a_storage_that_does_not_answer_is_not_an_answer(storage: CountingStorage) -> None:
    store(storage, b"one")
    look = FileCheck(storage, clock=Clock())
    look.run()
    storage._reachable = False

    with pytest.raises(ConnectionError):
        look.run()


def test_only_new_files_are_read_again_until_a_day_has_passed(storage: CountingStorage) -> None:
    first = store(storage, b"one")
    clock = Clock()
    look = FileCheck(storage, clock=clock)
    look.run()
    storage.read.clear()

    assert look.run().status == "valid"
    assert storage.read == []
    second = store(storage, b"two")
    look.run()
    assert storage.read == [second]

    clock.now += 25 * 3600
    storage.read.clear()
    assert look.run().status == "valid"
    assert sorted(storage.read) == sorted([first, second])


def test_a_file_changed_after_it_was_checked_is_noticed_at_once(storage: CountingStorage) -> None:
    key = store(storage, b"one")
    look = FileCheck(storage, clock=Clock())
    assert look.run().status == "valid"
    damage(storage, key)

    assert look.run().status == "invalid"


def test_a_file_that_is_gone_is_no_problem_because_it_may_have_been_too_old(storage: CountingStorage) -> None:
    key = store(storage, b"one")
    store(storage, b"two")
    look = FileCheck(storage, clock=Clock())
    look.run()
    del storage._objects["artifacts", key]

    result = look.run()
    assert (result.status, result.files, result.checked) == ("valid", 1, 1)


def test_many_files_are_checked_in_steps_and_not_called_valid_before(storage: CountingStorage, monkeypatch) -> None:
    monkeypatch.setattr(files_module, "STEP_SECONDS", 3.0)
    for i in range(12):
        store(storage, f"file {i}".encode())
    look = FileCheck(storage, clock=Clock(step=1.0))

    results = [look.run() for _ in range(12)]

    assert results[0].status == "checking"
    assert 0 < results[0].checked < results[1].checked
    assert results[0].checked + results[0].waiting == 12
    assert (results[-1].status, results[-1].checked) == ("valid", 12)


def test_a_file_larger_than_one_step_is_finished_and_never_held_whole(storage: CountingStorage, monkeypatch) -> None:
    """The hash goes on at the next request, otherwise such a file would wait for ever."""
    monkeypatch.setattr(files_module, "STEP_SECONDS", 3.0)
    monkeypatch.setattr(files_module, "PIECE_BYTES", 10)
    store(storage, b"x" * 200)
    look = FileCheck(storage, clock=Clock(step=1.0))

    results = [look.run() for _ in range(20)]

    assert (results[0].status, results[0].waiting) == ("checking", 1)
    assert results[-1].status == "valid"
    assert storage.pieces == [(offset, 10) for offset in range(0, 200, 10)]  # each once, and none is large


def test_files_over_the_limit_are_counted_as_waiting(storage: CountingStorage, monkeypatch) -> None:
    monkeypatch.setattr(files_module, "MOST_FILES", 3)
    for i in range(5):
        store(storage, f"file {i}".encode())

    result = check(storage)
    assert (result.status, result.files, result.checked, result.waiting) == ("checking", 5, 3, 2)


def test_the_list_of_problems_has_an_end_and_says_so(storage: CountingStorage) -> None:
    for i in range(30):
        damage(storage, store(storage, f"file {i}".encode()))

    problems = check(storage).problems
    assert len(problems) == 21
    assert problems[-1]["problem"] == "And 10 more"


def test_the_newest_files_are_listed_with_what_is_known_about_them(storage: CountingStorage) -> None:
    keys = []
    for i in range(30):
        content = f"file {i}".encode()
        keys.append(hash_to_key(hashlib.sha256(content).hexdigest()))
        labels = {"task_id": f"t-{i}", "processor_name": "probe", "name": f"r{i}.txt"}
        storage.put("artifacts", keys[-1], content, "text/plain", NOW + i, **labels)
    store(storage, b"an input", bucket="inputs")
    damage(storage, keys[29])
    storage.put("artifacts", keys[28], b"file 28", "text/plain", NOW + 100, task_id="t-28", name="r28.txt")
    storage.put("artifacts", keys[29], b"changed", "text/plain", NOW + 99, task_id="t-29", name="r29.txt")

    recent = check(storage).recent

    assert [file["task_id"] for file in recent] == ["t-28", "t-29", *(f"t-{i}" for i in range(27, 4, -1))]
    assert recent[2] == {
        "name": "r27.txt",
        "task_id": "t-27",
        "processor_name": "probe",
        "hash": hashlib.sha256(b"file 27").hexdigest(),
        "size": 7,
        "stored_at": "2027-01-15T08:00:27+00:00",
        "checked_at": "2027-01-15T08:00:00+00:00",
        "matches": True,
    }
    assert [file["matches"] for file in recent[:3]] == [True, False, True]


def test_new_files_are_checked_first_the_newest_before_the_others(storage: CountingStorage, monkeypatch) -> None:
    monkeypatch.setattr(files_module, "STEP_SECONDS", 1.0)
    for i in range(10):
        content = f"file {i}".encode()
        storage.put("artifacts", hash_to_key(hashlib.sha256(content).hexdigest()), content, "text/plain", NOW + i)
    look = FileCheck(storage, clock=Clock(step=1.0))

    known = [file["matches"] for file in look.run().recent]

    assert known[0] is True
    assert known[-1] is None
    assert known == sorted(known, key=lambda matches: matches is None)
    assert look.run().recent[-1]["checked_at"] is None


def test_who_made_a_recent_file_is_asked_once(storage: CountingStorage, monkeypatch) -> None:
    store(storage, b"one")
    asked = []
    original = storage.get_object_info
    monkeypatch.setattr(storage, "get_object_info", lambda ref: asked.append(ref.key) or original(ref))
    look = FileCheck(storage, clock=Clock())

    look.run()
    look.run()

    assert len(asked) == 1


def test_a_failed_question_about_a_recent_file_is_asked_again(storage: CountingStorage, monkeypatch) -> None:
    key = store(storage, b"one")
    look = FileCheck(storage, clock=Clock())
    with monkeypatch.context() as away:
        away.setattr(storage, "get_object_info", MagicMock(side_effect=OSError))
        assert look.run().recent[0]["name"] == key.split("/")[-1]

    assert look.run().recent[0]["name"] == "r.txt"
