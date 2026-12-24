"""The offsets to commit, and the note about what is stored beyond them."""

from __future__ import annotations

import random

import pytest

from src.app import stored_offsets
from src.app.stored_offsets import StoredOffsets, document_identity

P = ("metrics", 0)
Q = ("metrics", 1)


def _read(offsets: StoredOffsets, count: int, first: int = 0) -> None:
    for offset in range(first, first + count):
        offsets.read(P, offset)
        offsets.hold(P, offset)


def test_the_first_measurement_that_is_not_stored_is_the_next_one_to_read() -> None:
    offsets = StoredOffsets()
    offsets.start(P, 100, "")
    _read(offsets, 10, first=100)

    offsets.release({P: [100, 101, 104, 105, 109]})

    [progress] = offsets.due()
    assert progress == (P, 102, "stored:104:2,3,1")
    assert offsets.held == 5


def test_nothing_is_due_until_something_is_stored_and_again_until_it_is_confirmed() -> None:
    offsets = StoredOffsets()
    offsets.start(P, 0, "")
    _read(offsets, 2)
    assert offsets.due() == []

    offsets.release({P: [0]})
    assert offsets.due() == offsets.due() != []

    offsets.confirm(offsets.due())
    assert offsets.due() == []


def test_a_partition_without_progress_is_not_committed() -> None:
    offsets = StoredOffsets()
    offsets.start(P, 0, "")
    offsets.start(Q, 0, "")
    _read(offsets, 1)
    offsets.read(Q, 0)
    offsets.hold(Q, 0)

    offsets.release({P: [0]})

    assert [progress.partition for progress in offsets.due()] == [P]


@pytest.mark.parametrize("seed", range(20))
def test_the_next_reader_knows_exactly_what_is_stored(seed: int) -> None:
    chance = random.Random(seed)
    first, stored, note = 0, set(), ""
    for _ in range(5):  # one reader after the other
        offsets = StoredOffsets()
        offsets.start(P, first, note)
        for offset in range(first, chance.randrange(first + 1, first + 80)):
            assert offsets.read(P, offset) == (offset not in stored)
            if offset not in stored:
                offsets.hold(P, offset)
            if chance.random() < 0.3:
                held = offsets._partitions[P].held
                chosen = chance.sample(sorted(held), chance.randrange(len(held) + 1))
                offsets.release({P: chosen})
                stored.update(chosen)
        for _, first, note in offsets.due():  # noqa: B007  this is where the next one starts
            assert all(offset in stored for offset in range(first))


@pytest.mark.parametrize(
    "note",
    ["x", "stored:", "stored:1", "stored:1:", "stored:1:2,3", "stored:1:2,,3", "stored:-1:2", "{}", "stored:1:2 "],
)
def test_a_note_from_elsewhere_is_ignored_and_logged(note: str, caplog: pytest.LogCaptureFixture) -> None:
    offsets = StoredOffsets()
    offsets.start(P, 1, note)

    assert offsets.read(P, 1) is True
    assert "Ignored a note" in caplog.text


def test_a_note_never_gets_longer_than_kafka_takes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stored_offsets, "MAX_NOTE_LENGTH", 100)
    offsets = StoredOffsets()
    offsets.start(P, 0, "")
    _read(offsets, 1000)

    offsets.release({P: range(1, 1000, 2)})

    [progress] = offsets.due()
    assert offsets.is_scattered is True
    assert 50 < len(progress.note) <= 100
    offsets.release({P: range(0, 1000, 2)})
    assert offsets.due() == [(P, 1000, "")]
    assert offsets.is_scattered is False


def test_a_group_is_named_by_its_first_measurement_of_every_partition() -> None:
    name = document_identity({P: [5, 6], Q: [3]}, "e")

    assert name == document_identity({Q: [3, 9], P: [5]}, "e")
    assert name != document_identity({P: [5, 6]}, "e"), "it would replace the measurements of the other partition"
    assert name != document_identity({P: [6], Q: [3]}, "e")
