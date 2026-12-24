"""Users, roles and sessions, and that everything about them is logged."""

from __future__ import annotations

import contextlib
import sqlite3
import stat
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from src.access.accounts import Accounts, RefusedError, Role, SignInRefusedError
from src.access.journal import Journal
from src.access.store import Store

PASSWORD = "correct horse battery"


class Clock:
    now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(tmp_path / "data/dashboard.db")


@pytest.fixture
def accounts(store: Store, clock: Clock) -> Accounts:
    accounts = Accounts(store, clock)
    accounts.create("ada", Role.ADMIN, actor="command line", password=PASSWORD)
    return accounts


def logged(store: Store) -> list[tuple[str, str, str | None]]:
    return [(entry.action, entry.actor, entry.subject) for entry in reversed(Journal(store).entries())]


def test_signing_in_gives_a_session(accounts: Accounts) -> None:
    token = accounts.sign_in("Ada", PASSWORD, "10.0.0.1")  # capital letters do not matter in names

    user = accounts.user_of(token)
    assert (user.name, user.role, user.must_change_password) == ("ada", Role.ADMIN, False)
    assert accounts.user_of("made up") is None
    accounts.sign_out(token)
    assert accounts.user_of(token) is None


@pytest.mark.parametrize(("name", "password"), [("ada", "wrong"), ("nobody", PASSWORD), ("", ""), ("ada", "x" * 5000)])
def test_a_wrong_sign_in_does_not_say_what_was_wrong(accounts: Accounts, name: str, password: str) -> None:
    with pytest.raises(SignInRefusedError, match="^The name or the password is wrong$"):
        accounts.sign_in(name, password, "10.0.0.1")


def test_guessing_is_slowed_down_for_the_one_who_guesses(accounts: Accounts, clock: Clock) -> None:
    for _ in range(5):
        with pytest.raises(SignInRefusedError):
            accounts.sign_in("ada", "wrong", "10.0.0.1")

    with pytest.raises(SignInRefusedError) as refused:
        accounts.sign_in("ada", PASSWORD, "10.0.0.1")
    assert refused.value.wait_seconds > 0
    assert accounts.sign_in("ada", PASSWORD, "10.0.0.2")  # someone else is not locked out

    clock.now += 15 * 60 + 1
    assert accounts.sign_in("ada", PASSWORD, "10.0.0.1")


def test_a_session_ends_after_half_a_day_without_use_and_after_a_week(accounts: Accounts, clock: Clock) -> None:
    unused = accounts.sign_in("ada", PASSWORD, "a")
    clock.now += 12 * 3600 + 1
    assert accounts.user_of(unused) is None

    used = accounts.sign_in("ada", PASSWORD, "a")
    for _ in range(13):
        clock.now += 11 * 3600
        assert accounts.user_of(used)
    clock.now += 11 * 3600 * 3
    assert accounts.user_of(used) is None


def test_a_new_user_gets_a_password_for_the_first_time_only(accounts: Accounts) -> None:
    first = accounts.create("eve", Role.EDITOR, actor="ada")
    token = accounts.sign_in("eve", first, "a")
    assert accounts.user_of(token).must_change_password

    other = accounts.sign_in("eve", first, "b")
    accounts.change_password(token, first, PASSWORD)

    assert not accounts.user_of(token).must_change_password
    assert accounts.user_of(other) is None  # every other session ends
    with pytest.raises(SignInRefusedError):
        accounts.sign_in("eve", first, "a")


@pytest.mark.parametrize(
    ("current", "new", "reason"),
    [
        ("wrong", "another long password", "current password is wrong"),
        (PASSWORD, "short", "at least 12"),
        (PASSWORD, "x" * 201, "at most 200"),
        (PASSWORD, PASSWORD, "another one"),
    ],
)
def test_a_refused_password_changes_nothing(accounts: Accounts, current: str, new: str, reason: str) -> None:
    token = accounts.sign_in("ada", PASSWORD, "a")

    with pytest.raises(RefusedError, match=reason):
        accounts.change_password(token, current, new)

    assert accounts.sign_in("ada", PASSWORD, "a")


def test_a_password_must_not_be_the_name(accounts: Accounts) -> None:
    with pytest.raises(RefusedError, match="name"):
        accounts.create("long.name.here", Role.VIEWER, actor="ada", password="Long.Name.Here")


def test_a_role_counts_at_once(accounts: Accounts) -> None:
    accounts.create("eve", Role.EDITOR, actor="ada", password=PASSWORD)
    token = accounts.sign_in("eve", PASSWORD, "a")

    accounts.change_user("eve", "ada", role=Role.VIEWER)

    assert accounts.user_of(token).role is Role.VIEWER


def test_switching_off_or_a_new_password_ends_the_sessions(accounts: Accounts) -> None:
    accounts.create("eve", Role.EDITOR, actor="ada", password=PASSWORD)
    token = accounts.sign_in("eve", PASSWORD, "a")
    new = accounts.reset_password("eve", actor="ada")
    assert accounts.user_of(token) is None

    token = accounts.sign_in("eve", new, "a")
    accounts.change_user("eve", "ada", active=False)
    assert accounts.user_of(token) is None
    with pytest.raises(SignInRefusedError, match="wrong"):
        accounts.sign_in("eve", new, "a")

    accounts.change_user("eve", "ada", active=True)
    assert accounts.user_of(token) is None  # the old session does not come back


def test_one_administrator_always_remains(accounts: Accounts) -> None:
    with pytest.raises(RefusedError, match="last administrator"):
        accounts.change_user("ada", "ada", role=Role.EDITOR)
    with pytest.raises(RefusedError, match="last administrator"):
        accounts.change_user("ada", "ada", active=False)

    accounts.create("bob", Role.ADMIN, actor="ada", password=PASSWORD)
    accounts.change_user("ada", "bob", role=Role.EDITOR)
    assert [(user.name, user.role) for user in accounts.users()] == [("ada", Role.EDITOR), ("bob", Role.ADMIN)]


@pytest.mark.parametrize("name", ["", "a b", "<b>", "x" * 61, "ada", "ADA", "command line"])
def test_a_name_is_simple_and_free(accounts: Accounts, name: str) -> None:
    with pytest.raises(RefusedError):
        accounts.create(name, Role.VIEWER, actor="ada")


def test_everything_is_logged_and_no_password_is(accounts: Accounts, store: Store, tmp_path: Path) -> None:
    first = accounts.create("eve", Role.VIEWER, actor="ada")
    token = accounts.sign_in("eve", first, "10.0.0.1")
    accounts.change_password(token, first, "another long password")
    accounts.sign_out(token)
    with pytest.raises(SignInRefusedError):
        accounts.sign_in("eve", "a wrong password", "10.0.0.1")
    with pytest.raises(SignInRefusedError):
        accounts.sign_in("typed the password here", "x", "10.0.0.1")
    accounts.change_user("eve", "ada", role=Role.EDITOR)
    reset = accounts.reset_password("eve", actor="ada")
    accounts.change_user("eve", "ada", active=False)
    accounts.change_user("eve", "ada", active=True)

    assert logged(store)[1:] == [
        ("user_created", "ada", "eve"),
        ("signed_in", "eve", "eve"),
        ("password_changed", "eve", "eve"),
        ("signed_out", "eve", "eve"),
        ("sign_in_failed", "unknown", "eve"),
        ("sign_in_failed", "unknown", None),
        ("role_changed", "ada", "eve"),
        ("password_reset", "ada", "eve"),
        ("user_switched_off", "ada", "eve"),
        ("user_switched_on", "ada", "eve"),
    ]
    change = next(entry for entry in Journal(store).entries() if entry.action == "role_changed")
    assert (change.before, change.after) == ("viewer", "editor")
    content = b"".join(path.read_bytes() for path in (tmp_path / "data").iterdir())
    for secret in (PASSWORD, first, reset, token, "a wrong password", "typed the password here"):
        assert secret.encode() not in content


def test_nothing_changes_when_it_cannot_be_logged(accounts: Accounts, store: Store) -> None:
    with sqlite3.connect(store.path) as database:
        database.execute("CREATE TRIGGER full BEFORE INSERT ON log BEGIN SELECT RAISE(ABORT, 'disk is full'); END")
    database.close()

    with pytest.raises(sqlite3.DatabaseError):
        accounts.create("eve", Role.EDITOR, actor="ada")

    assert [user.name for user in accounts.users()] == ["ada"]


@pytest.mark.parametrize(
    "statement", ["UPDATE log SET actor = 'x'", "DELETE FROM log", "INSERT OR REPLACE INTO log SELECT * FROM log"]
)
def test_the_log_cannot_be_rewritten(accounts: Accounts, store: Store, statement: str) -> None:
    with pytest.raises(sqlite3.DatabaseError, match="final"), store.write() as database:
        database.execute(statement)


def test_only_the_owner_can_read_the_database(store: Store) -> None:
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.path.parent.stat().st_mode) == 0o700


def test_the_log_is_read_in_pages_and_by_kind(accounts: Accounts, store: Store) -> None:
    for _ in range(3):
        accounts.sign_in("ada", PASSWORD, "a")
    journal = Journal(store)

    newest = journal.entries(limit=2)
    older = journal.entries(limit=2, before=newest[-1].id)

    assert [entry.id for entry in (*newest, *older)] == sorted((e.id for e in journal.entries()), reverse=True)
    assert {entry.kind for entry in journal.entries(kinds=("user",))} == {"user"}
    assert journal.entries(kinds=("setting",)) == []


def test_guessing_many_names_is_slowed_down_too(accounts: Accounts) -> None:
    waits = []
    for i in range(40):
        with pytest.raises(SignInRefusedError) as refused:
            accounts.sign_in(f"name{i}", "wrong", "10.0.0.1")
        waits.append(refused.value.wait_seconds)

    assert waits[:20] == [0] * 20
    assert all(waits[30:])


def test_many_sign_ins_at_once_do_not_fill_the_memory(accounts: Accounts, monkeypatch: pytest.MonkeyPatch) -> None:
    """One check of a password needs 32 MB."""
    lock, running, most = threading.Lock(), [0], [0]

    def slow(*_args: object) -> bool:
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.02)
        with lock:
            running[0] -= 1
        return False

    monkeypatch.setattr("src.access.accounts.check_password_hash", slow)

    def attempt(i: int) -> None:
        with pytest.raises(SignInRefusedError):
            accounts.sign_in("ada", "wrong", f"10.0.0.{i}")

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(24)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert 1 <= most[0] <= 3


def test_being_blocked_is_logged_once(accounts: Accounts, store: Store) -> None:
    for _ in range(9):
        with pytest.raises(SignInRefusedError):
            accounts.sign_in("ada", "wrong", "10.0.0.1")

    actions = [action for action, _, _ in logged(store)[1:]]
    assert actions == ["sign_in_failed"] * 5 + ["sign_in_blocked"]


def test_someone_who_lost_the_role_meanwhile_changes_nothing(accounts: Accounts) -> None:
    accounts.create("bob", Role.ADMIN, actor="ada", password=PASSWORD)
    accounts.change_user("bob", "ada", role=Role.EDITOR)

    for act in (
        lambda: accounts.create("eve", Role.ADMIN, actor="bob"),
        lambda: accounts.reset_password("ada", actor="bob"),
        lambda: accounts.change_user("bob", "bob", role=Role.ADMIN),
    ):
        with pytest.raises(RefusedError, match="no longer"):
            act()
    assert [user.name for user in accounts.users()] == ["ada", "bob"]


def test_a_change_of_a_user_is_whole_or_not_at_all(accounts: Accounts) -> None:
    accounts.create("eve", Role.EDITOR, actor="ada", password=PASSWORD)
    with pytest.raises(RefusedError):
        accounts.change_user("ada", "ada", role=Role.ADMIN, active=False)
    accounts.change_user("eve", "ada", role=Role.VIEWER, active=False)

    eve = accounts.users()[1]
    assert (eve.role, eve.is_active) == (Role.VIEWER, False)


def test_a_backup_does_not_stop_a_change(accounts: Accounts, store: Store) -> None:
    with contextlib.closing(sqlite3.connect(store.path)) as backup:
        backup.execute("BEGIN")
        backup.execute("SELECT * FROM log").fetchall()
        accounts.create("eve", Role.EDITOR, actor="ada", password=PASSWORD)
        backup.execute("ROLLBACK")

    assert len(accounts.users()) == 2


def test_the_application_log_has_only_what_happened(accounts: Accounts, store: Store) -> None:
    with patch("src.access.store.logger") as logger:
        with contextlib.suppress(RuntimeError), store.write() as database:
            Journal(store).add(database, "user", "never_happened", "ada")
            raise RuntimeError
        assert logger.info.call_count == 0
        with store.write() as database:
            Journal(store).add(database, "user", "happened", "ada", after="two\nlines")
    [line] = [call.args[0] % call.args[1:] for call in logger.info.call_args_list]
    assert "\n" not in line


def test_one_user_cannot_keep_others_from_changing_their_password(accounts: Accounts) -> None:
    accounts.create("vic", Role.VIEWER, actor="ada", password=PASSWORD)
    token = accounts.sign_in("vic", PASSWORD, "a")
    for _ in range(40):
        with pytest.raises(RefusedError):
            accounts.change_password(token, "wrong", "another long password")

    ada = accounts.sign_in("ada", PASSWORD, "a")
    accounts.change_password(ada, PASSWORD, "another long password")


def test_right_passwords_do_not_use_up_the_attempts(accounts: Accounts) -> None:
    for _ in range(35):
        assert accounts.sign_in("ada", PASSWORD, "office")


def test_one_network_cannot_take_all_places_for_checking(accounts: Accounts, monkeypatch: pytest.MonkeyPatch) -> None:
    going_on = threading.Event()
    monkeypatch.setattr("src.access.accounts.check_password_hash", lambda *_: not going_on.wait(5))
    refused: list[int] = []

    def attempt(i: int) -> None:
        try:
            accounts.sign_in(f"n{i}", "wrong", f"2001:db8::{i:x}")  # all from one /64
        except SignInRefusedError as error:
            refused.append(error.wait_seconds)

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(12)]
    for thread in threads:
        thread.start()
    time.sleep(0.3)
    assert len([wait for wait in refused if wait]) == 8  # four may wait, the others are sent away at once
    going_on.set()
    for thread in threads:
        thread.join()


def test_a_session_that_ended_meanwhile_changes_nothing(accounts: Accounts) -> None:
    token = accounts.sign_in("ada", PASSWORD, "a")
    accounts.reset_password("ada", actor="command line")

    with pytest.raises(RefusedError, match="no longer"):
        accounts.create("eve", Role.ADMIN, actor="ada", session=token)


def test_many_threads_use_the_database_together(accounts: Accounts, store: Store) -> None:
    """SQLite 3.51.1 stops for ever when a database is opened and closed at the same time."""
    accounts.create("eve", Role.VIEWER, actor="ada", password=PASSWORD)
    token = accounts.sign_in("ada", PASSWORD, "a")

    def work(i: int) -> None:
        for step in range(20):
            assert accounts.user_of(token)
            accounts.change_user("eve", "ada", active=bool((i + step) % 2))
            Journal(store).entries(limit=5)

    threads = [threading.Thread(target=work, args=(i,), daemon=True) for i in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not any(thread.is_alive() for thread in threads)
