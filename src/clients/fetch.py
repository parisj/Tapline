"""Copies new files of other devices into the folders the pipeline watches. The devices are only read."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import threading
import time
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from src.clients.ssh import ConnectionFailedError, NotReadableError, Sftp
from src.dispatch.endings import UNFINISHED, takes
from src.observability.metrics import CLIENT_FILES, CLIENT_UP
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping

    from src.clients.config import Client, Clients, RemoteFolder
    from src.clients.ssh import Entry

logger = get_logger(__name__)

LOOK_SECONDS = 5.0
_LONGEST_WAIT = 60.0
_MOST_FILES = 100_000
_DEEPEST = 8
_KEEP_FREE = 1024**3
_SAVE_SECONDS = 5.0
_FORGET_SECONDS = 30 * 86400
State = tuple[int, int]  # size and time of the last change


class NoRoomError(OSError):
    """The disk of this machine is nearly full."""


class ClientFetcher:
    """One thread per client, so that a device that is switched off does not hold up the others."""

    def __init__(
        self,
        clients: Clients,
        targets: dict[str, Path],
        endings: Mapping[str, Collection[str]],
        data: Path,
        connect: Callable[[Client, Path], Sftp] = Sftp,
    ) -> None:
        identity = data / "ssh" / "id_ed25519"
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._targets = [targets[key] for key in clients.folders]
        for client in clients.clients.values():
            folders = [
                FolderCopy(folder, targets[folder.key], endings[folder.key], data / "clients" / f"{folder.key}.json")
                for folder in clients.folders.values()
                if folder.client == client.name
            ]
            if folders:
                work = threading.Thread(
                    target=self._run,
                    args=(client, folders, identity, connect),
                    name=f"fetch-{client.name}",
                    daemon=True,
                )
                self._threads.append(work)

    def start(self) -> None:
        """Begin to look. The folders for the copies are made first, so that the pipeline finds them."""
        for target in self._targets:
            target.mkdir(parents=True, exist_ok=True)
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        """Ask the threads to end, and give all of them together a moment. What they do can be broken off."""
        self._stop.set()
        until = time.monotonic() + 3
        for thread in self._threads:
            if thread.is_alive():
                thread.join(timeout=max(0.0, until - time.monotonic()))

    def _run(
        self, client: Client, folders: list[FolderCopy], identity: Path, connect: Callable[[Client, Path], Sftp]
    ) -> None:
        """Look again and again. Whatever goes wrong with this device, the others and the pipeline go on."""
        wait, said = LOOK_SECONDS, ""
        while not self._stop.is_set():
            try:
                with connect(client, identity) as sftp:  # One connection is used for as long as it lasts.
                    while not self._stop.is_set():
                        for folder in folders:
                            folder.look(sftp, self._stop)
                        CLIENT_UP.labels(client=client.name).set(1)
                        if said:
                            logger.info("%s can be read again", client.name)
                        wait, said = LOOK_SECONDS, ""
                        self._stop.wait(LOOK_SECONDS)
            except Exception as error:  # The device is away, the disk is full, or an answer nobody expected.
                CLIENT_UP.labels(client=client.name).set(0)
                if repr(error) != said:  # Said once and not with every attempt.
                    is_known = isinstance(error, OSError)
                    logger.warning(
                        "Files of %s cannot be fetched, trying again: %s", client.name, error, exc_info=not is_known
                    )
                said = repr(error)
                self._stop.wait(wait)
                wait = min(wait * 2, _LONGEST_WAIT)


class FolderCopy:
    """One folder of a client and its copy here.

    What was copied is remembered in a file, so that a copy can be moved away without coming back.
    """

    def __init__(self, remote: RemoteFolder, target: Path, endings: Collection[str], memory: Path) -> None:
        self._remote = remote
        self._target = target
        self._endings = endings
        self._memory = memory
        self._missing: dict[str, float] = {}  # since when a copied file is no longer there
        self._copied: dict[str, State] = self._remembered()
        self._seen: dict[str, State] = {}
        self._complained: set[str] = set()
        self._saved_at = 0.0

    def look(self, sftp: Sftp, stop: threading.Event) -> int:
        """Copy every file that is new and did not change since the last look. Returns how many."""
        found = {path: (entry.size, entry.changed_at) for path, entry in self._files(sftp)}
        ready = [path for path, state in found.items() if self._seen.get(path) == state != self._copied.get(path)]
        self._seen = found
        count = 0
        is_new = self._note_missing(found)
        try:
            for path in sorted(ready, key=lambda path: found[path][1]):
                if stop.is_set():
                    break
                try:
                    is_copied = self._copy(sftp, path, found[path])
                except (ConnectionFailedError, NoRoomError):
                    raise
                except OSError as error:  # This one cannot be read there or written here. The others can.
                    self._complain(path, error)
                    continue
                if is_copied:
                    self._copied[path] = found[path]
                    count += 1
                    is_new = True
                    CLIENT_FILES.labels(client=self._remote.client, directory_key=self._remote.key).inc()
                    if time.monotonic() - self._saved_at > _SAVE_SECONDS:
                        self._remember()
                        is_new = False
        finally:
            if is_new:
                self._remember()
        return count

    def _note_missing(self, found: dict[str, State]) -> bool:
        """Forget copied files that have been gone for long. Returns whether anything has to be saved.

        Not at once: a disk that is not there for a moment would bring back everything that was moved away.
        """
        now = time.time()
        before = dict(self._missing)
        self._missing = {path: before.get(path, now) for path in self._copied if path not in found}
        for path in [path for path, since in self._missing.items() if now - since > _FORGET_SECONDS]:
            del self._missing[path], self._copied[path]
        return self._missing != before

    def _complain(self, path: str, error: OSError) -> None:
        if path not in self._complained:
            self._complained.add(path)
            logger.warning("%s of the client %s is left out: %s", path, self._remote.client, error)

    def _files(self, sftp: Sftp) -> Iterator[tuple[str, Entry]]:
        """Yield every file with one of the wanted endings, by its path below the folder. Links are not followed."""
        waiting = [PurePosixPath()]
        count = 0
        while waiting:
            folder = waiting.pop()
            try:
                entries = sftp.look_into(str(PurePosixPath(self._remote.path) / folder))
            except NotReadableError as error:
                if not folder.parts:
                    raise  # the folder itself
                self._complain(str(folder), error)
                continue
            count += len(entries)
            if count > _MOST_FILES:
                msg = f"{self._remote.path} has more than {_MOST_FILES:,} files. Watch a smaller folder"
                raise ConnectionFailedError(msg)
            for entry in entries:
                if not _is_plain(entry.name):
                    continue  # also . and .. and everything that could lead out of the folder here
                path = folder / entry.name
                if entry.is_folder and len(path.parts) < _DEEPEST:
                    waiting.append(path)
                elif entry.is_file and takes(entry.name, self._endings):
                    yield str(path), entry

    def _copy(self, sftp: Sftp, path: str, state: State) -> bool:
        size, changed_at = state
        target = self._target / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(target.parent).free < size + _KEEP_FREE:
            msg = f"There is no room for {path} ({size / 1024**2:,.0f} MB)"
            raise NoRoomError(msg)
        part = target.with_name(target.name + UNFINISHED)  # The pipeline does not look at files with this ending.
        try:
            written = 0
            with part.open("wb") as file:
                for block in sftp.read(str(PurePosixPath(self._remote.path) / path)):
                    written += len(block)
                    if written > size:
                        break  # It grew. The next looks will find it with its new size.
                    file.write(block)
            if written != size:
                return False
            os.utime(part, (changed_at, changed_at))
            part.replace(target)
        finally:
            with contextlib.suppress(OSError):
                part.unlink(missing_ok=True)
        return True

    def _remembered(self) -> dict[str, State]:
        try:
            saved = json.loads(self._memory.read_text(encoding="utf-8"))
            if saved["path"] != self._remote.path or saved["client"] != self._remote.client:
                return {}  # The name now stands for another folder.
            self._missing = {path: float(since) for path, since in saved.get("missing", {}).items()}
            return {path: (size, changed_at) for path, (size, changed_at) in saved["files"].items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def _remember(self) -> None:
        self._memory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        saved: dict[str, object] = {"client": self._remote.client, "path": self._remote.path, "files": self._copied}
        saved["missing"] = self._missing
        part = self._memory.with_suffix(".part")
        part.write_text(json.dumps(saved), encoding="utf-8")
        part.replace(self._memory)
        self._saved_at = time.monotonic()


def _is_plain(name: str) -> bool:
    """Say whether this is a name and nothing else. It comes from another device."""
    if name in {"", ".", ".."} or "/" in name or "\\" in name or len(name.encode("utf-8", "surrogateescape")) > 200:
        return False
    return all(letter.isprintable() and not "\ud800" <= letter <= "\udfff" for letter in name)
