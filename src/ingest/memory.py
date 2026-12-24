"""What was processed, in one SQLite file, so that a restart does not begin from the start."""

from __future__ import annotations

import contextlib
import os
import sqlite3
import threading
from typing import TYPE_CHECKING, Any, NamedTuple

from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

logger = get_logger("pipeline.ingest.memory")

FILE = "ingest.db"
_VERSION = 1
_WAIT_SECONDS = 10.0
_BROKEN = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})
_TABLES = (
    """CREATE TABLE contents (
        folder TEXT NOT NULL, hash BLOB NOT NULL, PRIMARY KEY (folder, hash)
    ) WITHOUT ROWID""",
    # Only spares reading a file again. The path is bytes, because a name does not have to be UTF-8.
    """CREATE TABLE files (
        folder TEXT NOT NULL, path BLOB NOT NULL, size INTEGER NOT NULL, changed_at INTEGER NOT NULL,
        PRIMARY KEY (folder, path)
    ) WITHOUT ROWID""",
)


class FileState(NamedTuple):
    """What tells that a file did not change, without reading it."""

    size: int
    changed_at: int  # nanoseconds


class KnownFile(NamedTuple):
    """A file whose content was processed."""

    path: str
    state: FileState
    content: str  # SHA-256


class IngestMemory:
    """Knows which contents of a folder were processed, and which files need not be read again.

    One connection for the whole process, used by one thread at a time: SQLite 3.51.1 can stop for ever when one thread
    opens a database while another one closes it. Trouble with the file never raises. It is logged, and at worst files
    are processed again.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._unsaved: list[tuple[str, KnownFile]] = []
        self._is_failing = False
        if not path.exists():
            logger.info("Nothing was processed yet according to %s: every file in the folders is new", path)
        try:
            self._database = _connect(path)
        except (sqlite3.Error, OSError, ValueError) as error:
            self._database = self._new_database(error)
        self._changes = self._changes_elsewhere()

    def knows_file(self, folder: str, path: str, state: FileState) -> bool:
        """Say whether this file was processed and has not changed since."""
        found = self._ask("SELECT size, changed_at FROM files WHERE folder = ? AND path = ?", folder, os.fsencode(path))
        return found == state

    def knows_content(self, folder: str, content: str) -> bool:
        """Say whether a file with this content was processed in the folder, whatever its name."""
        if any(folder == key and content == file.content for key, file in self._unsaved):
            return True
        found = self._ask("SELECT 1 FROM contents WHERE folder = ? AND hash = ?", folder, bytes.fromhex(content))
        return found is not None

    def remember(self, folder: str, files: Iterable[KnownFile]) -> None:
        """Remember files as processed. What cannot be saved is known until the end of the process."""
        with self._lock:
            self._unsaved += [(folder, file) for file in files]
            self._save()

    def refresh(self) -> bool:
        """Save what could not be saved before. Returns whether another process has made this one forget something."""
        with self._lock:
            self._save()
            try:
                changes = self._changes_elsewhere()
            except sqlite3.Error as error:
                self._start_anew(error)
                return False
            is_changed, self._changes = changes != self._changes, changes
            return is_changed

    def close(self) -> None:
        """Close the file. Nothing can be asked or remembered afterwards."""
        with self._lock:
            self._database.close()

    def _ask(self, question: str, *values: object) -> tuple[Any, ...] | None:
        with self._lock:
            try:
                answer: tuple[Any, ...] | None = self._database.execute(question, values).fetchone()
            except sqlite3.Error as error:
                self._start_anew(error)
                return None
            return answer

    def _save(self) -> None:
        if not self._unsaved:
            return
        try:
            self._write()
        except sqlite3.Error as error:
            if _is_broken(error):
                self._start_anew(error)
                with contextlib.suppress(sqlite3.Error):  # The next look tries again, and says it then.
                    self._write()
            elif not self._is_failing:  # Said once: the disk is full, or another program holds the file.
                self._is_failing = True
                logger.error(  # noqa: TRY400  the reason is in the message
                    "What was processed could not be saved to %s, trying again: %s. Until then, a restart processes "
                    "the newest files again",
                    self._path,
                    error,
                )
            return
        if self._is_failing:
            self._is_failing = False
            logger.info("What was processed is saved to %s again", self._path)

    def _write(self) -> None:
        with _transaction(self._database):
            self._database.executemany(
                "INSERT OR IGNORE INTO contents VALUES (?, ?)",
                [(folder, bytes.fromhex(file.content)) for folder, file in self._unsaved],
            )
            self._database.executemany(
                "INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?)",
                [(folder, os.fsencode(file.path), *file.state) for folder, file in self._unsaved],
            )
        self._unsaved.clear()

    def _changes_elsewhere(self) -> int:
        """Return a number that changes when another process writes to the file, and not when this one does."""
        [number] = self._database.execute("PRAGMA data_version").fetchone()
        return int(number)

    def _start_anew(self, error: Exception) -> None:
        with contextlib.suppress(sqlite3.Error):
            self._database.close()
        self._database = self._new_database(error)
        self._changes = self._changes_elsewhere()

    def _new_database(self, error: Exception) -> sqlite3.Connection:
        """Put a file that cannot be used aside and begin with an empty one, in memory if there is no other way."""
        try:
            aside = _put_aside(self._path)
            database = _connect(self._path)
        except (sqlite3.Error, OSError, ValueError) as second:
            logger.error(  # noqa: TRY400  both reasons are in the message
                "What was processed cannot be kept in %s: %s (%s). The pipeline works, but after a restart every file "
                "still in the folders is processed again",
                self._path,
                error,
                second,
            )
            database = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
            _create(database)
            return database
        logger.error(
            "%s, which says what was processed, cannot be used: %s. It is kept as %s and a new one begins. Files still "
            "in the folders can be processed again, at the latest after a restart",
            self._path,
            error,
            aside.name,
        )
        return database


def forget(path: Path, folder: str) -> int:
    """Forget everything about a folder, from another process than the pipeline. Returns how many contents it was.

    Raises:
        sqlite3.Error, OSError, ValueError: The file cannot be used. It is left as it is

    """
    with contextlib.closing(_connect(path)) as database, _transaction(database):
        count = database.execute("DELETE FROM contents WHERE folder = ?", (folder,)).rowcount
        database.execute("DELETE FROM files WHERE folder = ?", (folder,))
    return count


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600)
    database = sqlite3.connect(path, timeout=_WAIT_SECONDS, isolation_level=None, check_same_thread=False)
    try:
        [version] = database.execute("PRAGMA user_version").fetchone()
        if version not in {0, _VERSION}:
            msg = f"it was written by another version of Tapline (format {version}, not {_VERSION})"
            raise ValueError(msg)
        database.execute("PRAGMA journal_mode = WAL")  # A backup that reads does not hold up the pipeline.
        if version == 0:
            _create(database)
    except BaseException:
        database.close()
        raise
    return database


def _create(database: sqlite3.Connection) -> None:
    with _transaction(database):
        [version] = database.execute("PRAGMA user_version").fetchone()
        if version == 0:  # Otherwise another process was faster.
            for table in _TABLES:
                database.execute(table)
            database.execute(f"PRAGMA user_version = {_VERSION}")


@contextlib.contextmanager
def _transaction(database: sqlite3.Connection) -> Iterator[None]:
    database.execute("BEGIN IMMEDIATE")
    try:
        yield
        database.execute("COMMIT")
    except BaseException:
        if database.in_transaction:
            database.execute("ROLLBACK")
        raise


def _is_broken(error: sqlite3.Error) -> bool:
    code = getattr(error, "sqlite_errorcode", None)
    return code is not None and code & 0xFF in _BROKEN


def _put_aside(path: Path) -> Path:
    """Rename the file with what SQLite keeps next to it. An older one that was put aside is replaced."""
    aside = path.with_name(f"{path.name}.broken")
    for ending in ("", "-wal", "-shm"):
        aside.with_name(aside.name + ending).unlink(missing_ok=True)  # They only belong together with their own file.
        with contextlib.suppress(FileNotFoundError):
            path.with_name(path.name + ending).replace(aside.with_name(aside.name + ending))
    return aside
