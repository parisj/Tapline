"""Reads files of another device through the ``ssh`` program of this machine.

``ssh`` does everything that has to do with security: keys, encryption, and the identity of the other side. What is here
is the part of the SFTP protocol (version 3) that lists folders and reads files. It knows no way to change anything.
https://datatracker.ietf.org/doc/html/draft-ietf-secsh-filexfer-02
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import math
import os
import select
import stat
import struct
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Self, cast

from src.clients.config import Client, ClientsError, is_address

if TYPE_CHECKING:
    from collections.abc import Iterator
    from types import TracebackType

CONNECT_SECONDS = 8
_SILENT_SECONDS = 10
_ANSWER_SECONDS = 20.0  # for one answer, so that a device that hangs is noticed
_MOST_ENTRIES = 100_000
_KEPT_ERRORS = 4000
_LONGEST_PACKET = 1 << 20
_BLOCK = 32 * 1024
_AHEAD = 32  # requests on their way at the same time, so that the distance does not slow down a large file
_INIT, _VERSION, _OPEN, _CLOSE, _READ, _OPENDIR, _READDIR = 1, 2, 3, 4, 5, 11, 12
_STATUS, _HANDLE, _DATA, _NAME = 101, 102, 103, 104
_EOF, _NO_SUCH_FILE, _DENIED = 1, 2, 3


_MAKING_KEY = threading.Lock()


class ConnectionFailedError(OSError):
    """The other device cannot be read. The message says why, for whoever added it."""


class NotReadableError(OSError):
    """One file or folder cannot be read. The connection is fine, and so may be everything else."""


@dataclass(frozen=True)
class Entry:
    """What a folder of the other device contains."""

    name: str
    size: int
    changed_at: int
    is_file: bool
    is_folder: bool


class Identity:
    """The key Tapline identifies itself with. The public part has to be put on every device."""

    def __init__(self, directory: Path) -> None:
        self.path = directory / "ssh" / "id_ed25519"

    def public(self) -> str:
        """Return the public key, and make a pair the first time."""
        with _MAKING_KEY:
            if not self.path.exists():
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                command = ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "tapline", "-f", str(self.path)]
                _run(command, "A key could not be made")
        # Always taken from the private key, so that it does not matter whether the other file is there.
        kind, key, *_ = _run(["ssh-keygen", "-y", "-f", str(self.path)], "The key cannot be read").split()
        return f"{kind} {key} tapline"


def host_key_of(address: str, port: int) -> str:
    """Ask a device for the key it proves its identity with."""
    if not is_address(address) or not 0 < port < 65536:
        msg = f"{address[:80]!r} is no address, such as 192.168.1.30"
        raise ClientsError(msg)
    command = ["ssh-keyscan", "-T", str(CONNECT_SECONDS), "-p", str(port), "-t", "ed25519,ecdsa,rsa", "--", address]
    found = _run(command, f"{address} does not answer on port {port}. Is SSH switched on there?")
    keys = [line.split(None, 1)[1].strip() for line in found.splitlines() if line and not line.startswith("#")]
    if not keys:
        msg = f"{address} does not answer on port {port}. Is SSH switched on there?"
        raise ConnectionFailedError(msg)
    order = ("ssh-ed25519", "ecdsa", "ssh-rsa")
    return min(keys, key=lambda key: next((i for i, kind in enumerate(order) if key.startswith(kind)), len(order)))


def fingerprint(host_key: str) -> str:
    """Return the short form of a host key, as the device itself shows it."""
    digest = hashlib.sha256(base64.b64decode(host_key.split()[1])).digest()
    return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


class Sftp:
    """One connection to one device. To be used in a ``with`` statement."""

    def __init__(self, client: Client, identity: Path, seconds: float | None = None) -> None:
        """Prepare a connection. ``seconds`` limits all of it, for somebody who waits."""
        self._client = client
        self._identity = identity
        self._request = 0
        self._until = math.inf if seconds is None else time.monotonic() + seconds
        self._is_lost = False
        self._buffer = bytearray()
        self._errors = bytearray()

    def __enter__(self) -> Self:
        """Connect."""
        self._stack = contextlib.ExitStack()
        try:
            known = self._stack.enter_context(tempfile.NamedTemporaryFile("w", prefix="tapline-", suffix=".known"))
            host = self._client.address if self._client.port == 22 else f"[{self._client.address}]:{self._client.port}"
            known.write(f"{host} {self._client.host_key}\n")
            known.flush()
            self._process = subprocess.Popen(
                self._command(known.name), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )
            self._stack.callback(self._end)
            self._listener = threading.Thread(target=self._keep_errors, name="ssh-errors", daemon=True)
            self._listener.start()
            self._send(_INIT, struct.pack(">I", 3))
            kind, _ = self._receive()
            if kind != _VERSION:
                msg = f"{self._client.name} does not offer SFTP"
                raise ConnectionFailedError(msg)
        except BaseException:
            self._stack.close()
            raise
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        """Disconnect."""
        self._stack.close()

    def look_into(self, folder: str) -> list[Entry]:
        """Return what is in a folder, without what is below it."""
        handle = self._handle(_OPENDIR, _string(folder.encode()), folder)
        entries: list[Entry] = []
        try:
            while True:
                kind, answer = self._ask(_READDIR, _string(handle))
                if kind == _STATUS and answer.number() == _EOF:
                    return entries
                if kind != _NAME:
                    msg = f"{folder} on {self._client.name} cannot be listed"
                    raise NotReadableError(msg)
                count = answer.number()
                if not 0 < count <= _MOST_ENTRIES - len(entries):
                    msg = f"{folder} on {self._client.name} has more than {_MOST_ENTRIES:,} entries, or never ends"
                    raise ConnectionFailedError(msg)
                for _ in range(count):
                    name = answer.string().decode("utf-8", "surrogateescape")
                    answer.string()  # the same as ls -l would show it
                    size, mode, changed_at = answer.attributes()
                    entries.append(Entry(name, size, changed_at, stat.S_ISREG(mode), stat.S_ISDIR(mode)))
        except ConnectionFailedError:
            self._is_lost = True
            raise
        finally:
            self._close(handle)

    def read(self, file: str) -> Iterator[bytes]:
        """Yield the content of a file, block by block."""
        handle = self._handle(_OPEN, _string(file.encode("utf-8", "surrogateescape")) + struct.pack(">II", 1, 0), file)
        waiting: dict[int, tuple[int, int]] = {}  # request: position, length
        done: dict[int, bytes] = {}
        asked = position = 0
        is_end = False
        try:
            while True:
                while not is_end and len(waiting) + len(done) < _AHEAD:
                    waiting[self._send_read(handle, asked, _BLOCK)] = (asked, _BLOCK)
                    asked += _BLOCK
                if not waiting:
                    return
                kind, answer = self._receive()
                expected = waiting.pop(answer.number(), None)
                if expected is None:
                    raise self._confused()
                at, length = expected
                if kind == _DATA:
                    block = answer.string()
                    if not 0 < len(block) <= length:
                        raise self._confused()
                    done[at] = block
                    if len(block) < length:  # A short answer is allowed anywhere, so the rest is asked for again.
                        waiting[self._send_read(handle, at + len(block), length - len(block))] = (
                            at + len(block),
                            length - len(block),
                        )
                elif kind == _STATUS and answer.number() == _EOF:
                    is_end = True
                else:
                    msg = f"{file} on {self._client.name} cannot be read"
                    raise NotReadableError(msg)
                while position in done:
                    block = done.pop(position)
                    position += len(block)
                    yield block
        except ConnectionFailedError:
            self._is_lost = True
            waiting.clear()
            raise
        finally:
            for _ in waiting:  # Their answers would be taken for those of the next request.
                self._receive()
            self._close(handle)

    def _command(self, known_hosts: str) -> list[str]:
        options = {
            "BatchMode": "yes",  # never ask anybody
            "IdentitiesOnly": "yes",
            "StrictHostKeyChecking": "yes",
            "UserKnownHostsFile": known_hosts,
            "GlobalKnownHostsFile": "/dev/null",
            "ConnectTimeout": str(CONNECT_SECONDS),
            "ServerAliveInterval": str(_SILENT_SECONDS),
            "ServerAliveCountMax": "2",
            "ClearAllForwardings": "yes",
            "ForwardAgent": "no",
            "PermitLocalCommand": "no",
        }
        return [
            *(
                "ssh",
                "-F",
                "/dev/null",
                "-i",
                str(self._identity),
                "-p",
                str(self._client.port),
                "-l",
                self._client.user,
            ),
            *(part for name, value in options.items() for part in ("-o", f"{name}={value}")),
            *("-s", "--", self._client.address, "sftp"),
        ]

    def _handle(self, kind: int, content: bytes, path: str) -> bytes:
        answered, answer = self._ask(kind, content)
        if answered == _HANDLE:
            return answer.string()
        reasons = {_NO_SUCH_FILE: "does not exist", _DENIED: "may not be read by this user"}
        reason = reasons.get(answer.number(), "cannot be opened") if answered == _STATUS else "cannot be opened"
        msg = f"{path} {reason} on {self._client.name}"
        raise NotReadableError(msg)

    def _close(self, handle: bytes) -> None:
        if not self._is_lost:  # Otherwise nobody is there to answer.
            with contextlib.suppress(ConnectionFailedError):
                self._ask(_CLOSE, _string(handle))

    def _ask(self, kind: int, content: bytes) -> tuple[int, _Answer]:
        """Send a request and return its answer. Nothing else may be on its way."""
        self._request += 1
        self._send(kind, struct.pack(">I", self._request) + content)
        answered, answer = self._receive()
        if answer.number() != self._request:
            raise self._confused()
        return answered, answer

    def _confused(self) -> ConnectionFailedError:
        return ConnectionFailedError(f"{self._client.name} answered something else than what was asked")

    def _send_read(self, handle: bytes, position: int, length: int) -> int:
        self._request += 1
        self._send(_READ, struct.pack(">I", self._request) + _string(handle) + struct.pack(">QI", position, length))
        return self._request

    def _send(self, kind: int, content: bytes) -> None:
        pipe = cast("BinaryIO", self._process.stdin)
        try:
            pipe.write(struct.pack(">IB", len(content) + 1, kind) + content)
            pipe.flush()
        except OSError as error:
            raise self._failure() from error

    def _receive(self) -> tuple[int, _Answer]:
        until = min(self._until, time.monotonic() + _ANSWER_SECONDS)
        [length] = struct.unpack(">I", self._take(4, until))
        if not 0 < length <= _LONGEST_PACKET:
            msg = f"{self._client.name} does not speak SFTP. Does something print a text when this user signs in?"
            raise ConnectionFailedError(msg)
        packet = self._take(length, until)
        return packet[0], _Answer(packet[1:])

    def _take(self, length: int, until: float) -> bytes:
        pipe = cast("BinaryIO", self._process.stdout).fileno()
        while len(self._buffer) < length:
            ready, _, _ = select.select([pipe], [], [], max(0.0, until - time.monotonic()))
            if not ready:
                msg = f"{self._client.name} does not answer any more"
                raise ConnectionFailedError(msg)
            block = os.read(pipe, 65536)
            if not block:
                raise self._failure()
            self._buffer += block
        content = bytes(self._buffer[:length])
        del self._buffer[:length]
        return content

    def _keep_errors(self) -> None:
        """Read what ssh complains about, and keep the start of it. The other side can make it endless."""
        pipe = cast("BinaryIO", self._process.stderr)
        with contextlib.suppress(OSError, ValueError):
            while block := os.read(pipe.fileno(), 65536):
                self._errors += block[: _KEPT_ERRORS - len(self._errors)]

    def _failure(self) -> ConnectionFailedError:
        """Turn what ssh said into something that helps."""
        with contextlib.suppress(subprocess.TimeoutExpired):
            self._process.wait(timeout=2)
        self._listener.join(timeout=1)
        said = bytes(self._errors).decode(errors="replace").strip()
        name, address = self._client.name, self._client.address
        for part, meaning in (
            ("Permission denied", f"{name} does not know the key of Tapline for the user {self._client.user} yet"),
            ("HOST IDENTIFICATION HAS CHANGED", f"{address} is not the device it was: it has another host key"),
            ("Host key verification failed", f"{address} is not the device it was: it has another host key"),
            ("Connection refused", f"{address} does not accept SSH on port {self._client.port}"),
            ("timed out", f"{address} does not answer"),
            ("No route to host", f"{address} cannot be reached"),
            ("Could not resolve", f"{address} is not known in this network"),
            ("subsystem request failed", f"{name} does not offer SFTP"),
        ):
            if part in said:
                return ConnectionFailedError(meaning)
        return ConnectionFailedError(
            f"The connection to {name} ended: {said.splitlines()[-1] if said else 'no reason given'}"
        )

    def _end(self) -> None:
        with contextlib.suppress(OSError):
            cast("BinaryIO", self._process.stdin).close()
        self._process.terminate()
        try:
            self._process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
        self._listener.join(timeout=1)
        for pipe in (self._process.stdout, self._process.stderr):
            with contextlib.suppress(OSError):
                cast("BinaryIO", pipe).close()


class _Answer:
    """Takes a packet apart, from its start to its end."""

    def __init__(self, content: bytes) -> None:
        self._content = content
        self._at = 0

    def number(self) -> int:
        return int(self._unpack(">I"))

    def string(self) -> bytes:
        length = self.number()
        if self._at + length > len(self._content):
            msg = "The other device sent an answer that is too short"
            raise ConnectionFailedError(msg)
        self._at += length
        return self._content[self._at - length : self._at]

    def attributes(self) -> tuple[int, int, int]:
        """Return size, mode and time of the last change. What is not sent is 0."""
        flags = self.number()
        size = int(self._unpack(">Q")) if flags & 1 else 0
        if flags & 2:
            self._unpack(">Q")  # user and group
        mode = self.number() if flags & 4 else 0
        changed_at = 0
        if flags & 8:
            self.number()
            changed_at = self.number()
        if flags & 0x80000000:
            for _ in range(self.number()):
                self.string()
                self.string()
        return size, mode, changed_at

    def _unpack(self, form: str) -> Any:  # noqa: ANN401  what struct returns
        size = struct.calcsize(form)
        if self._at + size > len(self._content):
            msg = "The other device sent an answer that is too short"
            raise ConnectionFailedError(msg)
        [value] = struct.unpack_from(form, self._content, self._at)
        self._at += size
        return value


def _string(content: bytes) -> bytes:
    return struct.pack(">I", len(content)) + content


def _run(command: list[str], problem: str) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=CONNECT_SECONDS * 4)
    except FileNotFoundError as error:
        msg = f"The program {command[0]} is missing on the machine of Tapline. It belongs to OpenSSH"
        raise ConnectionFailedError(msg) from error
    except subprocess.TimeoutExpired as error:
        raise ConnectionFailedError(problem) from error
    if done.returncode != 0:
        raise ConnectionFailedError(problem)
    return done.stdout
