"""The log of changes is a chain too, so that a changed entry is noticed."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from src.access import store as store_module
from src.access.journal import Journal
from src.access.store import Store

COLUMNS = {
    "at": 1.0,
    "kind": "user",
    "action": "other",
    "actor": "eve",
    "via": "a key",
    "subject": "other",
    "place": "other.toml",
    "before": '"x"',
    "after": '"x"',
    "reason": "other",
    "detail": "other",
    "address": "192.0.2.9",
    "previous_hash": "x",
    "hash": "x",
}


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "dashboard.db"


def add(journal: Journal, *names: str) -> None:
    for name in names:
        with journal.store.write() as database:
            journal.add(database, "setting", "changed", "ada", name, before=1.5, after=["ä"], reason="why")


def by_hand(path: Path, statement: str, *values: object) -> None:
    """Do what someone with access to the file could do."""
    with sqlite3.connect(path) as database:
        for name in ("log_is_not_changed", "log_is_not_deleted"):
            database.execute(f"DROP TRIGGER IF EXISTS {name}")
        database.execute(statement, values)
    database.close()


def test_entries_form_a_chain(path: Path) -> None:
    journal = Journal(Store(path), now=lambda: 1_800_000_000.0)
    assert (journal.verify().status, journal.verify().newest_hash) == ("no_entries", None)
    add(journal, "a", "b", "c")

    result = journal.verify()
    assert (result.status, result.entries, result.old_entries, result.problems) == ("valid", 3, 0, [])
    assert result.newest_at == "2027-01-15T08:00:00+00:00"
    assert len(result.newest_hash) == 64


def test_the_chain_goes_on_after_a_restart_and_from_another_process(path: Path) -> None:
    add(Journal(Store(path)), "a")
    here, there = Journal(Store(path)), Journal(Store(path))
    add(here, "b")
    add(there, "c")
    add(here, "d")

    assert (here.verify().status, here.verify().entries) == ("valid", 4)


def test_a_change_that_is_taken_back_leaves_no_gap(path: Path) -> None:
    journal = Journal(Store(path))
    add(journal, "a")

    def fail() -> None:
        with journal.store.write() as database:
            journal.add(database, "setting", "changed", "ada", "lost")
            raise RuntimeError

    with pytest.raises(RuntimeError):
        fail()
    add(journal, "b")

    assert (journal.verify().status, journal.verify().entries) == ("valid", 2)


@pytest.mark.parametrize("column", COLUMNS)
@pytest.mark.parametrize("number", [1, 2, 3])
def test_changing_any_column_is_noticed(path: Path, column: str, number: int) -> None:
    store = Store(path)
    add(Journal(store), "a", "b", "c")
    store.close()
    by_hand(path, f"UPDATE log SET {column} = ? WHERE id = ?", COLUMNS[column], number)  # noqa: S608  own names

    result = Journal(Store(path)).verify()
    assert result.status == "invalid"
    assert any(f"Entry {number} " in problem or f"Entry {number + 1} " in problem for problem in result.problems)


def test_every_column_is_tried(path: Path) -> None:
    Store(path).close()
    database = sqlite3.connect(path)
    names = {row[1] for row in database.execute("PRAGMA table_info(log)")}
    database.close()
    assert names == COLUMNS.keys() | {"id"}


@pytest.mark.parametrize("number", [1, 2, 3])
def test_removing_an_entry_is_noticed_also_the_first_and_the_last(path: Path, number: int) -> None:
    store = Store(path)
    add(Journal(store), "a", "b", "c")
    store.close()
    by_hand(path, "DELETE FROM log WHERE id = ?", number)

    assert Journal(Store(path)).verify().status == "invalid"


def test_removing_everything_is_noticed(path: Path) -> None:
    store = Store(path)
    add(Journal(store), "a", "b")
    store.close()
    by_hand(path, "DELETE FROM log")

    assert Journal(Store(path)).verify().status == "invalid"


def test_adding_an_entry_after_a_removed_one_does_not_hide_it(path: Path) -> None:
    store = Store(path)
    add(Journal(store), "a", "b")
    store.close()
    by_hand(path, "DELETE FROM log WHERE id = 2")
    journal = Journal(Store(path))
    add(journal, "c")

    assert journal.verify().status == "invalid"


def old_database(path: Path, entries: int) -> None:
    """A database as the version before wrote it."""
    with sqlite3.connect(path) as database:
        for statement in store_module._statements(store_module.SCHEMA_2):
            database.execute(statement)
        database.execute("INSERT INTO salt VALUES ('s')")
        database.execute("INSERT INTO users (name, role, password_hash, must_change_password, created_at)"
                         " VALUES ('ada', 'admin', 'x', 0, 1)")  # fmt: skip
        for i in range(entries):
            database.execute("INSERT INTO log (at, kind, action, actor) VALUES (?, 'user', 'x', 'ada')", (i,))
        database.execute("PRAGMA user_version = 2")
    database.close()


def test_entries_from_before_are_kept_and_counted_as_not_covered(path: Path) -> None:
    old_database(path, 3)
    journal = Journal(Store(path))
    before = journal.verify()
    assert (before.status, before.entries, before.old_entries) == ("not_covered", 3, 3)
    add(journal, "new")

    result = journal.verify()
    assert (result.status, result.entries, result.old_entries) == ("valid", 4, 3)
    assert [entry.actor for entry in journal.entries()] == ["ada"] * 4
    with journal.store.read() as database:
        assert [row["name"] for row in database.execute("SELECT name FROM users")] == ["ada"]


def test_a_covered_entry_cannot_be_passed_off_as_an_old_one(path: Path) -> None:
    old_database(path, 2)
    store = Store(path)
    add(Journal(store), "a", "b")
    store.close()
    by_hand(path, "UPDATE log SET actor = 'eve', hash = NULL, previous_hash = NULL WHERE id = 3")

    assert Journal(Store(path)).verify().status == "invalid"


def test_the_log_stays_final_after_the_migration(path: Path) -> None:
    old_database(path, 1)
    store = Store(path)
    for statement in ("UPDATE log SET actor = 'x'", "DELETE FROM log"):
        with pytest.raises(sqlite3.IntegrityError, match="final"), store.write() as database:
            database.execute(statement)


def test_a_database_of_a_later_version_is_refused(path: Path) -> None:
    Store(path).close()
    with sqlite3.connect(path) as database:
        database.execute("PRAGMA user_version = 99")
    database.close()

    with pytest.raises(ValueError, match="another version"):
        Store(path)
