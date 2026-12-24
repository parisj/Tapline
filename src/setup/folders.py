"""Adds and removes watched folders and other devices, from the dashboard and from Claude."""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from typing import TYPE_CHECKING

from src.access.accounts import Role
from src.clients.config import Client, ClientsError, load_clients
from src.clients.ssh import ConnectionFailedError, Identity, NotReadableError, Sftp, host_key_of
from src.setup.extend import (
    CONFIG,
    RefusedError,
    add_client,
    planned,
    remove_client,
    stop_watching,
    watch_folder,
)

if TYPE_CHECKING:
    from pathlib import Path

    from src.access.accounts import Caller
    from src.setup.edit import SettingsEditor


_LONGEST_NAME = 100
_CHECK_SECONDS = 20.0


@dataclass(frozen=True)
class Checked:
    """What came of connecting to a device."""

    is_connected: bool
    message: str


def inside(folder: str, project: Path) -> str:
    """Allow only folders below ``input``. Others can be added on the command line."""
    normal = posixpath.normpath(folder.strip() or ".")
    if any(len(part) > _LONGEST_NAME for part in normal.split("/")):
        msg = f"A name of a folder has at most {_LONGEST_NAME} characters here"
        raise RefusedError(msg)
    if not normal.isprintable():
        msg = "The folder has characters that cannot be part of a name"
        raise RefusedError(msg)
    root = (project / "input").resolve()  # It may be a link to a larger disk.
    if not normal.startswith("input/") or not (project / normal).resolve().is_relative_to(root):
        msg = "The folder has to be below input, such as input/parts"
        raise RefusedError(msg)
    return normal


class Folders:
    """Everything that decides where files come from."""

    def __init__(self, project: Path, editor: SettingsEditor, data: Path, *, allow_clients: bool = True) -> None:
        self._project = project
        self._editor = editor
        self._identity = Identity(data)
        self._allow_clients = allow_clients

    def public_key(self) -> str:
        """Return what has to be put on a device to let Tapline in. The key can only read files there."""
        self._require_clients()
        return f'restrict,command="internal-sftp -R" {self._identity.public()}'

    def add_client(self, client: str, address: str, user: str, port: int, caller: Caller, reason: str) -> None:
        """Add a device. The key it shows now is the one it has to show from now on."""
        self._require_clients()
        self._editor.require(caller, Role.DEVELOPER)  # before anything is connected
        try:
            found = Client(client, address.strip(), user.strip(), host_key_of(address.strip(), port), port)
        except (ClientsError, ConnectionFailedError) as error:
            raise RefusedError(str(error)) from error
        self._editor.write(lambda: planned(add_client, found, self._project), caller, reason)

    def remove_client(self, client: str, caller: Caller, reason: str) -> None:
        """Forget a device that no folder uses any more."""
        self._editor.write(lambda: planned(remove_client, client, self._project), caller, reason)

    def check(self, client: str, path: str | None = None) -> Checked:
        """Connect to a device and look into a folder, or into the one it opens by itself."""
        self._require_clients()
        try:
            known = load_clients(self._project / CONFIG / "clients.toml")
        except ValueError as error:
            msg = f"clients.toml is wrong: {error}"
            raise RefusedError(msg) from error
        if client not in known.clients:
            msg = f"There is no client {client}"
            raise RefusedError(msg)
        paths = [path] if path else [folder.path for folder in known.folders.values() if folder.client == client]
        self._identity.public()
        try:
            with Sftp(known.clients[client], self._identity.path, seconds=_CHECK_SECONDS) as sftp:
                counts = [f"{one}: {sum(e.is_file for e in sftp.look_into(one)):,} files" for one in paths or ["."]]
        except (ConnectionFailedError, NotReadableError) as error:
            return Checked(is_connected=False, message=str(error))
        return Checked(is_connected=True, message=f"Connected. {'. '.join(counts)}" if paths else "Connected")

    def watch(self, folder: str, processor: str, caller: Caller, reason: str, client: str | None = None) -> None:
        """Let a processor watch one more folder, on this machine or on another device."""
        if client is None:
            self._editor.write(
                lambda: planned(watch_folder, inside(folder, self._project), processor, self._project), caller, reason
            )
            return
        self._require_clients()
        self._editor.write(
            lambda: planned(watch_folder, folder.strip(), processor, self._project, client), caller, reason
        )

    def stop(self, key: str, caller: Caller, reason: str) -> None:
        """Stop watching a folder. Files, settings and results stay."""
        self._editor.write(lambda: planned(stop_watching, key, self._project), caller, reason)

    def _require_clients(self) -> None:
        if not self._allow_clients:
            msg = "Other devices cannot be connected in the demo"
            raise RefusedError(msg)
