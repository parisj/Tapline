"""Which other devices there are, and which of their folders are watched: ``src/config/clients.toml``."""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from ipaddress import ip_address
from typing import TYPE_CHECKING, Any

from src.config.base import load_toml_or_empty

if TYPE_CHECKING:
    from pathlib import Path

FILE = "clients.toml"
_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9-]{0,62})(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}))*")
_USER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@\\ -]{0,63}")
_KEY = re.compile(r"(ssh-ed25519|ecdsa-sha2-nistp(256|384|521)|ssh-rsa) [A-Za-z0-9+/]+={0,3}")


class ClientsError(ValueError):
    """The file does not describe a client or a folder in the right way."""


@dataclass(frozen=True)
class Client:
    """Another device. ``host_key`` is what it proves its identity with."""

    name: str
    address: str
    user: str
    host_key: str
    port: int = 22

    def __post_init__(self) -> None:
        """Refuse everything that could be taken for something else, such as an option of ssh."""
        if not _NAME.fullmatch(self.name):
            msg = f"{self.name[:50]!r} cannot be the name of a client. Use small letters, digits and underscores"
            raise ClientsError(msg)
        if not is_address(self.address):
            msg = f"{self.address[:80]!r} is no address, such as 192.168.1.30"
            raise ClientsError(msg)
        if not _USER.fullmatch(self.user):
            msg = f"{self.user[:80]!r} cannot be the name of a user"
            raise ClientsError(msg)
        if isinstance(self.port, bool) or not isinstance(self.port, int) or not 0 < self.port < 65536:
            msg = "The port must be a number from 1 to 65535"
            raise ClientsError(msg)
        if not _is_host_key(self.host_key):
            msg = f"The host key of {self.name} is missing or wrong"
            raise ClientsError(msg)


@dataclass(frozen=True)
class RemoteFolder:
    """A folder of a client. ``key`` is the name of the folder in ``pipeline.toml`` that gets the copies."""

    key: str
    client: str
    path: str

    def __post_init__(self) -> None:
        """Refuse a path that is none."""
        if not self.path.strip() or len(self.path) > 500 or re.search(r"[\x00-\x1f\x7f]", self.path):
            msg = f"The path of the folder {self.key} on its client is missing or wrong"
            raise ClientsError(msg)


@dataclass(frozen=True)
class Clients:
    """Everything in the file."""

    clients: dict[str, Client]
    folders: dict[str, RemoteFolder]


def is_address(text: str) -> bool:
    """Say whether this is an IP address or the name of a host."""
    address, _, zone = text.partition("%")  # fe80::1%eth0 names the network card too
    if zone and not re.fullmatch(r"[A-Za-z0-9._-]{1,30}", zone):
        return False
    try:
        ip_address(address)
    except ValueError:
        return bool(_HOST.fullmatch(text)) and len(text) <= 253
    return True


def _is_host_key(text: str) -> bool:
    """Say whether this is one whole key: the text after its kind begins with the kind once more."""
    if not _KEY.fullmatch(text):
        return False
    kind, _, content = text.partition(" ")
    try:
        decoded = base64.b64decode(content, validate=True)
    except ValueError:
        return False
    return decoded[4 : 4 + len(kind)] == kind.encode() and len(decoded) > len(kind) + 8


def load_clients(path: Path) -> Clients:
    """Read the file. Without one there are no clients."""
    document = load_toml_or_empty(path)
    clients = {name: _client(name, table) for name, table in _tables(document, "client").items()}
    folders = {}
    for key, table in _tables(document, "folder").items():
        folder = RemoteFolder(key, _text(table, "client", key), _text(table, "path", key))
        if folder.client not in clients:
            msg = f"The folder {key} is on {folder.client}, and there is no such client"
            raise ClientsError(msg)
        folders[key] = folder
    return Clients(clients, folders)


def _client(name: str, table: dict[str, Any]) -> Client:
    return Client(
        name,
        _text(table, "address", name),
        _text(table, "user", name),
        _text(table, "host_key", name),
        table.get("port", 22),
    )


def _tables(document: dict[str, Any], name: str) -> dict[str, dict[str, Any]]:
    tables = document.get(name, {})
    if not isinstance(tables, dict) or not all(isinstance(table, dict) for table in tables.values()):
        msg = f"[{name}.<name>] must be tables"
        raise ClientsError(msg)
    return tables


def _text(table: dict[str, Any], name: str, where: str) -> str:
    value = table.get(name)
    if not isinstance(value, str):
        msg = f"{where} needs {name}"
        raise ClientsError(msg)
    return value
