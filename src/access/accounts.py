"""Users with their roles, and their sessions. Every change is logged together with the change itself."""

from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from ipaddress import ip_address, ip_network
from typing import TYPE_CHECKING

from werkzeug.security import check_password_hash, generate_password_hash

from src.access.journal import Journal

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Callable, Iterator

    from src.access.store import Connection, Store

MIN_PASSWORD = 12
MAX_PASSWORD = 200
UNUSED_SECONDS = 12 * 3600
SESSION_SECONDS = 7 * 86400
_ATTEMPTS = 5  # for one name from one address
_ATTEMPTS_OF_ADDRESS = 30  # for any names
_CHECKS_AT_ONCE = 3  # each needs 32 MB
_CHECK_WAIT_SECONDS = 5
_WAITING_OF_ADDRESS = 4
_ATTEMPTS_SECONDS = 15 * 60
KEY_PREFIX = "tapline_"  # so that a scanner for secrets recognises one that ends up in a file
KEY_DAYS = (30, 90, 365)
_KEY_NAME = 40
_KEYS = 20
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+-]{0,59}")
COMMAND_LINE = "command line"
_RESERVED = {"unknown"}  # how the log names someone who did not sign in
_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # without those that look alike


class Role(StrEnum):
    """What someone may do. Each role may do everything the ones before it may."""

    VIEWER = "viewer"  # read the log of the settings
    EDITOR = "editor"  # change settings and try them
    DEVELOPER = "developer"  # write the code of processors, which means to run code on the machine
    ADMIN = "admin"  # manage users

    def includes(self, other: Role) -> bool:
        """Say whether this role may do what the other one may."""
        order = list(Role)
        return order.index(self) >= order.index(other)


@dataclass(frozen=True)
class User:
    """A user as others may see it, without the password."""

    name: str
    role: Role
    is_active: bool
    must_change_password: bool
    created_at: float
    signed_in_at: float | None


@dataclass(frozen=True)
class Key:
    """An access key as its owner may see it, without the key itself."""

    id: int
    name: str
    role: Role
    created_at: float
    ends_at: float
    used_at: float | None


@dataclass(frozen=True)
class Caller:
    """Who wants to change something, and in what way they came: with a session, a key or the command line."""

    name: str
    role: Role
    via: str | None = None
    still: Callable[[Connection, Role], None] | None = None

    def permit(self, database: Connection, role: Role) -> None:
        """Raise when they may not, or no longer. To be asked inside of the transaction that changes something."""
        if self.still:
            self.still(database, role)
        elif not self.role.includes(role):
            msg = f"{self.name} may not do this"
            raise RefusedError(msg)


class RefusedError(ValueError):
    """Nothing was changed, and the message says why."""


class SignInRefusedError(RefusedError):
    """Signing in failed. ``wait_seconds`` is set after too many attempts."""

    def __init__(self, message: str, wait_seconds: int = 0) -> None:
        super().__init__(message)
        self.wait_seconds = wait_seconds


class Accounts:
    """Everything about users and sessions."""

    def __init__(self, store: Store, now: Callable[[], float] = time.time) -> None:
        self._store = store
        self._now = now
        self._journal = Journal(store, now)
        self._attempts = _Attempts(now)
        self._checks = threading.BoundedSemaphore(_CHECKS_AT_ONCE)
        self._nobody = generate_password_hash(secrets.token_hex())

    # Sessions

    def sign_in(self, name: str, password: str, address: str) -> str:
        """Return the token of a new session.

        Raises:
            SignInRefusedError: Without saying whether the name or the password was wrong

        """
        with self._store.read() as database:
            row = database.execute("SELECT * FROM users WHERE name = ?", (name,)).fetchone()
        wait, is_new = self._attempts.begin(name, address)
        if wait:
            if is_new:  # Once is enough. Otherwise whoever tries could fill the log.
                with self._store.write() as database:
                    subject = row["name"] if row else None
                    self._journal.add(database, "access", "sign_in_blocked", "unknown", subject, address=address)
            msg = "Too many attempts"
            raise SignInRefusedError(msg, wait)
        # An unknown name takes as long as a known one. Otherwise the time would tell which names exist.
        with self._attempts.waiting(address):
            is_right = self._is_right(row["password_hash"] if row else self._nobody, password)
        with self._store.write() as database:
            # Read again: the password check takes long enough for an administrator to switch the user off.
            now = database.execute("SELECT * FROM users WHERE name = ?", (name,)).fetchone()
            if is_right and row and now and now["is_active"] and now["password_hash"] == row["password_hash"]:
                token = secrets.token_urlsafe(32)
                self._drop_old_sessions(database)
                database.execute(
                    "INSERT INTO sessions VALUES (?, ?, ?, ?)", (_hash(token), row["id"], self._now(), self._now())
                )
                database.execute("UPDATE users SET signed_in_at = ? WHERE id = ?", (self._now(), row["id"]))
                self._journal.add(database, "access", "signed_in", row["name"], row["name"], address=address)
                self._attempts.forget(name, address)
                return token
            # A name nobody has is not written down: people type passwords into the wrong field.
            subject = row["name"] if row else None
            self._journal.add(database, "access", "sign_in_failed", "unknown", subject, address=address)
        msg = "The name or the password is wrong"
        raise SignInRefusedError(msg)

    def user_of(self, token: str) -> User | None:
        """Return who a session belongs to, or None when it has ended."""
        now = self._now()
        with self._store.read() as database:
            row = database.execute(
                "SELECT users.*, sessions.used_at FROM sessions JOIN users ON users.id = sessions.user_id"
                " WHERE token_hash = ? AND is_active AND sessions.used_at > ? AND sessions.created_at > ?",
                (_hash(token), now - UNUSED_SECONDS, now - SESSION_SECONDS),
            ).fetchone()
        if row is None:
            return None
        if now - row["used_at"] > 60:  # Once a minute is enough to know that a session is in use.
            with self._store.write() as database:
                database.execute("UPDATE sessions SET used_at = ? WHERE token_hash = ?", (now, _hash(token)))
        return _user(row)

    def caller(self, user: User, token: str) -> Caller:
        """Return the user of a session as someone who can change something."""
        return Caller(user.name, user.role, still=lambda db, role: self.permit(db, user.name, role, token))

    # Access keys

    def create_key(self, token: str, name: str, role: Role, days: int) -> str:
        """Return a new access key for the user of this session. It can never do more than the user."""
        user = self.user_of(token)
        if user is None or user.must_change_password:
            msg = "Sign in first"
            raise RefusedError(msg)
        if not name.strip() or len(name) > _KEY_NAME:
            msg = f"A key needs a name with at most {_KEY_NAME} characters"
            raise RefusedError(msg)
        if days not in KEY_DAYS:
            msg = f"A key is valid for {', '.join(map(str, KEY_DAYS))} days"
            raise RefusedError(msg)
        key = KEY_PREFIX + secrets.token_urlsafe(32)
        now = self._now()
        with self._store.write() as database:
            self.permit(database, user.name, role, token)  # nobody can give away more than they have
            row = self._row(database, user.name)
            [count] = database.execute("SELECT count(*) FROM keys WHERE user_id = ?", (row["id"],)).fetchone()
            if count >= _KEYS:
                msg = f"There are {_KEYS} keys already. Remove one first"
                raise RefusedError(msg)
            database.execute(
                "INSERT INTO keys (key_hash, user_id, name, role, created_at, ends_at) VALUES (?, ?, ?, ?, ?, ?)",
                (_hash(key), row["id"], name.strip(), role.value, now, now + days * 86400),
            )
            self._journal.add(database, "user", "key_created", user.name, name.strip(), after=role.value)
        return key

    def keys(self, name: str) -> list[Key]:
        """Return the access keys of a user, the newest first."""
        with self._store.read() as database:
            rows = database.execute(
                "SELECT keys.* FROM keys JOIN users ON users.id = user_id WHERE users.name = ? ORDER BY keys.id DESC",
                (name,),
            ).fetchall()
        return [
            Key(row["id"], row["name"], Role(row["role"]), row["created_at"], row["ends_at"], row["used_at"])
            for row in rows
        ]

    def remove_key(self, token: str, key_id: int) -> None:
        """Remove an access key of the user of this session. It stops working at once."""
        user = self.user_of(token)
        if user is None:
            msg = "Sign in first"
            raise RefusedError(msg)
        with self._store.write() as database:
            self.permit(database, user.name, Role.VIEWER, token)
            row = database.execute(
                "SELECT keys.name FROM keys JOIN users ON users.id = user_id WHERE keys.id = ? AND users.name = ?",
                (key_id, user.name),
            ).fetchone()
            if row is None:
                msg = "There is no such key"
                raise RefusedError(msg)
            database.execute("DELETE FROM keys WHERE id = ?", (key_id,))
            self._journal.add(database, "user", "key_removed", user.name, row["name"])

    def caller_with_key(self, key: str) -> Caller | None:
        """Return whom an access key belongs to, with the smaller of both roles, or None when it is not valid."""
        with self._store.read() as database:
            row = self._key_row(database, key)
        if row is None:
            return None
        if self._now() - (row["used_at"] or 0) > 60:
            with self._store.write() as database:
                database.execute("UPDATE keys SET used_at = ? WHERE key_hash = ?", (self._now(), _hash(key)))

        def still(database: Connection, role: Role) -> None:
            now = self._key_row(database, key)
            if now is None or not _smaller(now).includes(role):
                msg = f"This needs the role {role.value}, for the user and for the access key"
                raise RefusedError(msg)

        return Caller(row["user_name"], _smaller(row), row["name"], still)

    def _key_row(self, database: Connection, key: str) -> sqlite3.Row | None:
        row: sqlite3.Row | None = database.execute(
            "SELECT keys.name, keys.role, keys.used_at, users.name AS user_name, users.role AS user_role"
            " FROM keys JOIN users ON users.id = user_id"
            " WHERE key_hash = ? AND ends_at > ? AND is_active AND NOT must_change_password",
            (_hash(key), self._now()),
        ).fetchone()
        return row

    def sign_out(self, token: str) -> None:
        """End a session."""
        with self._store.write() as database:
            row = database.execute(
                "SELECT name FROM sessions JOIN users ON users.id = user_id WHERE token_hash = ?", (_hash(token),)
            ).fetchone()
            if row:
                database.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash(token),))
                self._journal.add(database, "access", "signed_out", row["name"], row["name"])

    def change_password(self, token: str, current: str, new: str) -> None:
        """Set the password of the user of this session, and end all their other sessions."""
        user = self.user_of(token)
        if user is None:
            msg = "The session has ended"
            raise RefusedError(msg)
        wait, _ = self._attempts.begin(user.name)
        if wait:
            msg = "Too many attempts. Try again in a quarter of an hour"
            raise RefusedError(msg)
        with self._store.read() as database:
            old = self._row(database, user.name)["password_hash"]
        if not self._is_right(old, current):
            msg = "The current password is wrong"
            raise RefusedError(msg)
        self._attempts.forget(user.name)
        if new == current:
            msg = "Choose another one than the current password"
            raise RefusedError(msg)
        hashed = self._hashed(user.name, new)
        with self._store.write() as database:
            row = self._row(database, user.name)
            if row["password_hash"] != old:
                msg = "The password was changed meanwhile"
                raise RefusedError(msg)
            database.execute(
                "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?", (hashed, row["id"])
            )
            database.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash != ?", (row["id"], _hash(token)))
            self._journal.add(database, "user", "password_changed", user.name, user.name)

    # Administration

    def users(self) -> list[User]:
        """Return all users by name."""
        with self._store.read() as database:
            return [_user(row) for row in database.execute("SELECT * FROM users ORDER BY name COLLATE NOCASE")]

    def create(self, name: str, role: Role, actor: str, password: str | None = None, session: str | None = None) -> str:
        """Create a user and return the password. Without one given it is made up, and has to be changed at once."""
        if not _NAME.fullmatch(name) or name.lower() in _RESERVED:
            msg = "A name has 1 to 60 letters, digits and . _ @ + - and starts with a letter or a digit"
            raise RefusedError(msg)
        first = password or _made_up()
        hashed = self._hashed(name, first)
        with self._store.write() as database:
            self.permit(database, actor, Role.ADMIN, session)
            if database.execute("SELECT 1 FROM users WHERE name = ?", (name,)).fetchone():
                msg = f"There is already a user {name}"
                raise RefusedError(msg)
            database.execute(
                "INSERT INTO users (name, role, password_hash, must_change_password, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (name, role.value, hashed, password is None, self._now()),
            )
            self._journal.add(database, "user", "user_created", actor, name, after=role.value)
        return first

    def change_user(
        self,
        name: str,
        actor: str,
        *,
        role: Role | None = None,
        active: bool | None = None,
        session: str | None = None,
    ) -> None:
        """Give a user another role, or switch them off or on: all of it or nothing.

        A role counts at once, for open sessions too. Users are not deleted, because the log names them.
        """
        with self._store.write() as database:
            self.permit(database, actor, Role.ADMIN, session)
            row = self._row(database, name)
            if role is not None and row["role"] != role:
                if role is not Role.ADMIN:
                    self._keep_an_admin(database, row)
                database.execute("UPDATE users SET role = ? WHERE id = ?", (role.value, row["id"]))
                self._journal.add(
                    database, "user", "role_changed", actor, row["name"], before=row["role"], after=role.value
                )
                row = self._row(database, name)
            if active is not None and bool(row["is_active"]) != active:
                if not active:
                    self._keep_an_admin(database, row)
                    database.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],))
                    database.execute("DELETE FROM keys WHERE user_id = ?", (row["id"],))
                database.execute("UPDATE users SET is_active = ? WHERE id = ?", (active, row["id"]))
                action = "user_switched_on" if active else "user_switched_off"
                self._journal.add(database, "user", action, actor, row["name"])

    def reset_password(self, name: str, actor: str, session: str | None = None) -> str:
        """Return a new password for the user, which has to be changed at once. Their sessions and keys end."""
        new = _made_up()
        hashed = self._hashed(name, new)
        with self._store.write() as database:
            self.permit(database, actor, Role.ADMIN, session)
            row = self._row(database, name)
            database.execute(
                "UPDATE users SET password_hash = ?, must_change_password = 1 WHERE id = ?", (hashed, row["id"])
            )
            database.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],))
            database.execute("DELETE FROM keys WHERE user_id = ?", (row["id"],))
            self._journal.add(database, "user", "password_reset", actor, row["name"])
        return new

    @staticmethod
    def permit(database: Connection, actor: str, role: Role, session: str | None = None) -> None:
        """Raise when someone lost the role or the session between the request and the change.

        Whoever has the command line may do everything.
        """
        if actor == COMMAND_LINE:
            return
        row = database.execute("SELECT id, role FROM users WHERE name = ? AND is_active", (actor,)).fetchone()
        is_allowed = row is not None and Role(row["role"]).includes(role)
        if is_allowed and session is not None:
            is_allowed = bool(
                database.execute(
                    "SELECT 1 FROM sessions WHERE token_hash = ? AND user_id = ?", (_hash(session), row["id"])
                ).fetchone()
            )
        if not is_allowed:
            msg = f"{actor} may no longer do this"
            raise RefusedError(msg)

    def _is_right(self, hashed: str, password: str) -> bool:
        with self._one_of_few_checks():
            return check_password_hash(hashed, password[: MAX_PASSWORD + 1])

    def _hashed(self, name: str, password: str) -> str:
        if len(password) < MIN_PASSWORD:
            msg = f"A password has at least {MIN_PASSWORD} characters"
            raise RefusedError(msg)
        if len(password) > MAX_PASSWORD:
            msg = f"A password has at most {MAX_PASSWORD} characters"
            raise RefusedError(msg)
        if password.lower() == name.lower():
            msg = "The password must not be the name"
            raise RefusedError(msg)
        with self._one_of_few_checks():
            return generate_password_hash(password)

    @contextmanager
    def _one_of_few_checks(self) -> Iterator[None]:
        """Let only a few passwords be checked at once. Each needs much memory, which is what makes guessing slow."""
        if not self._checks.acquire(timeout=_CHECK_WAIT_SECONDS):
            msg = "Too many people sign in at the moment"
            raise SignInRefusedError(msg, _CHECK_WAIT_SECONDS)
        try:
            yield
        finally:
            self._checks.release()

    @staticmethod
    def _row(database: sqlite3.Connection, name: str) -> sqlite3.Row:
        row: sqlite3.Row | None = database.execute("SELECT * FROM users WHERE name = ?", (name,)).fetchone()
        if row is None:
            msg = f"There is no user {name}"
            raise RefusedError(msg)
        return row

    @staticmethod
    def _keep_an_admin(database: sqlite3.Connection, row: sqlite3.Row) -> None:
        others = database.execute(
            "SELECT 1 FROM users WHERE role = 'admin' AND is_active AND id != ?", (row["id"],)
        ).fetchone()
        if row["role"] == Role.ADMIN and row["is_active"] and not others:
            msg = f"{row['name']} is the last administrator. Make someone else one first"
            raise RefusedError(msg)

    def _drop_old_sessions(self, database: sqlite3.Connection) -> None:
        now = self._now()
        database.execute(
            "DELETE FROM sessions WHERE used_at <= ? OR created_at <= ?", (now - UNUSED_SECONDS, now - SESSION_SECONDS)
        )


class _Attempts:
    """Counts attempts per name and address, and per address. They count when they begin, so many at once do too."""

    def __init__(self, now: Callable[[], float]) -> None:
        self._now = now
        self._lock = threading.Lock()
        self._begun: dict[tuple[str, str], list[float]] = {}
        self._refused: dict[tuple[str, str], float] = {}
        self._waiting: Counter[str] = Counter()

    def begin(self, name: str, address: str | None = None) -> tuple[int, bool]:
        """Return the seconds to wait, 0 when another attempt is allowed, and whether the waiting starts now."""
        start = self._now() - _ATTEMPTS_SECONDS
        limits = self._limits(name, address)
        with self._lock:
            fresh = {key: [at for at in times if at > start] for key, times in self._begun.items()}
            self._begun = {key: times for key, times in fresh.items() if times}
            self._refused = {key: at for key, at in self._refused.items() if at > start}
            for key, limit in limits.items():
                times = self._begun.get(key, [])
                if len(times) >= limit:
                    is_new = key not in self._refused
                    self._refused.setdefault(key, self._now())
                    return int(times[0] - start) + 1, is_new
            for key in limits:
                self._begun.setdefault(key, []).append(self._now())
            return 0, False

    def forget(self, name: str, address: str | None = None) -> None:
        """Start to count anew after the right password. Wrong attempts with other names still count."""
        own, *others = self._limits(name, address)
        with self._lock:
            mine = len(self._begun.pop(own, []))
            for key in others:
                self._begun[key] = self._begun.get(key, [])[: -mine or None] if mine else self._begun.get(key, [])

    @contextmanager
    def waiting(self, address: str) -> Iterator[None]:
        """Let only a few attempts of one network wait for their check, so that it cannot take all places."""
        network = _network(address)
        with self._lock:
            if self._waiting[network] >= _WAITING_OF_ADDRESS:
                msg = "Too many attempts at once"
                raise SignInRefusedError(msg, _CHECK_WAIT_SECONDS)
            self._waiting[network] += 1
        try:
            yield
        finally:
            with self._lock:
                self._waiting[network] -= 1
                self._waiting += Counter()  # drops those that are 0

    @staticmethod
    def _limits(name: str, address: str | None) -> dict[tuple[str, str], int]:
        own = hashlib.sha256(name.lower().encode()).hexdigest()  # Names can be as long as someone likes.
        if address is None:
            return {(own, ""): _ATTEMPTS}
        network = _network(address)
        return {(own, network): _ATTEMPTS, ("", network): _ATTEMPTS_OF_ADDRESS}


def _network(address: str) -> str:
    """Return what belongs to one connection. With IPv6 everybody has a whole /64 of addresses."""
    try:
        ip = ip_address(address)
    except ValueError:
        return address
    return str(ip_network((ip, 64), strict=False)) if ip.version == 6 else address


def _smaller(row: sqlite3.Row) -> Role:
    key, user = Role(row["role"]), Role(row["user_role"])
    return key if user.includes(key) else user


def _user(row: sqlite3.Row) -> User:
    return User(
        name=row["name"],
        role=Role(row["role"]),
        is_active=bool(row["is_active"]),
        must_change_password=bool(row["must_change_password"]),
        created_at=row["created_at"],
        signed_in_at=row["signed_in_at"],
    )


def _hash(token: str) -> str:
    """The database holds only this, so that a copy of it does not open a session. A token needs no salt."""
    return hashlib.sha256(token.encode()).hexdigest()


def _made_up() -> str:
    """Return a password that can be read out and typed on a phone: four groups of four."""
    return "-".join("".join(secrets.choice(_LETTERS) for _ in range(4)) for _ in range(4))
