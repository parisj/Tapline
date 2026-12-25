"""Folders of other devices, read from a real SSH server."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src.access.accounts import Caller, Role
from src.access.journal import Journal
from src.access.store import Store
from src.clients.config import Client, Clients, ClientsError, RemoteFolder, load_clients
from src.clients.fetch import ClientFetcher, FolderCopy, _is_plain
from src.clients.ssh import ConnectionFailedError, Identity, NotReadableError, Sftp, fingerprint, host_key_of
from src.setup.edit import SettingsEditor
from src.setup.extend import RefusedError
from src.setup.folders import Folders
from src.setup.review import review
from tests.unit.ssh_device import SSHD, Device, device

needs_sshd = pytest.mark.skipif(SSHD is None, reason="needs the program sshd")
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGFh"


@pytest.fixture(scope="module")
def running(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Device]:
    other = device(tmp_path_factory.mktemp("device") / "x")
    yield other
    other.stop()


@pytest.fixture
def pc(running: Device) -> Device:
    subprocess.run(["rm", "-rf", str(running.files)], check=True)
    running.files.mkdir()
    return running


def put(path: Path, content: bytes, at: int = 1_800_000_000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (at, at))


def copy_of(pc: Device, here: Path) -> FolderCopy:
    remote = RemoteFolder("scans", "line_pc", str(pc.files))
    return FolderCopy(remote, here / "input/scans", {".png"}, here / "data/clients/scans.json")


@needs_sshd
class TestReading:
    def test_a_folder_is_listed(self, pc: Device) -> None:
        put(pc.files / "a.png", b"12345")
        (pc.files / "sub").mkdir()
        with Sftp(pc.client, pc.identity) as sftp:
            found = {entry.name: entry for entry in sftp.look_into(str(pc.files))}

        assert (found["a.png"].size, found["a.png"].changed_at) == (5, 1_800_000_000)
        assert (found["a.png"].is_file, found["sub"].is_folder) == (True, True)

    @pytest.mark.parametrize("size", [0, 1, 32 * 1024, 32 * 1024 + 1, 5_000_000])
    def test_a_file_arrives_as_it_is(self, pc: Device, size: int) -> None:
        content = os.urandom(size)
        put(pc.files / "a.png", content)
        with Sftp(pc.client, pc.identity) as sftp:
            assert b"".join(sftp.read(str(pc.files / "a.png"))) == content
            assert [entry.name for entry in sftp.look_into(str(pc.files)) if entry.is_file] == [
                "a.png"
            ]  # still in step

    def test_reading_can_be_left_early(self, pc: Device) -> None:
        put(pc.files / "a.png", os.urandom(3_000_000))
        with Sftp(pc.client, pc.identity) as sftp:
            blocks = sftp.read(str(pc.files / "a.png"))
            next(blocks)
            blocks.close()
            assert len(b"".join(sftp.read(str(pc.files / "a.png")))) == 3_000_000

    def test_what_is_wrong_is_said(self, pc: Device, tmp_path: Path) -> None:
        with (
            Sftp(pc.client, pc.identity) as sftp,
            pytest.raises(NotReadableError, match=r"nowhere does not exist on line_pc"),
        ):
            sftp.look_into("/nowhere")
        stranger = Identity(tmp_path)
        stranger.public()
        with (
            pytest.raises(ConnectionFailedError, match="does not know the key of Tapline"),
            Sftp(pc.client, stranger.path),
        ):
            pass
        with (
            pytest.raises(ConnectionFailedError, match="not the device it was"),
            Sftp(replace(pc.client, host_key=KEY), pc.identity),
        ):
            pass
        with (
            pytest.raises(ConnectionFailedError, match="does not accept SSH"),
            Sftp(replace(pc.client, port=1), pc.identity),
        ):
            pass

    def test_the_key_of_a_device_has_a_short_form(self, pc: Device) -> None:
        shown = subprocess.run(
            ["ssh-keygen", "-lf", str(pc.config.parent / "host.pub")], capture_output=True, text=True, check=True
        ).stdout
        assert fingerprint(pc.client.host_key) in shown
        with pytest.raises(ConnectionFailedError, match="Is SSH switched on"):
            host_key_of("127.0.0.1", 1)


@needs_sshd
class TestCopying:
    def test_a_file_is_copied_once_it_stands_still(self, pc: Device, tmp_path: Path) -> None:
        put(pc.files / "sub/a.png", b"first")
        put(pc.files / "note.txt", b"no picture")
        copy, stop = copy_of(pc, tmp_path), threading.Event()
        with Sftp(pc.client, pc.identity) as sftp:
            assert copy.look(sftp, stop) == 0  # seen for the first time
            put(pc.files / "sub/a.png", b"first and more", 1_800_000_005)
            assert copy.look(sftp, stop) == 0  # it still grows
            assert copy.look(sftp, stop) == 1
            assert copy.look(sftp, stop) == 0

        here = tmp_path / "input/scans"
        assert [str(p.relative_to(here)) for p in here.rglob("*") if p.is_file()] == ["sub/a.png"]
        assert (here / "sub/a.png").read_bytes() == b"first and more"
        assert (here / "sub/a.png").stat().st_mtime == 1_800_000_005
        assert (pc.files / "sub/a.png").exists()  # nothing changes there

    def test_what_was_moved_away_does_not_come_back(self, pc: Device, tmp_path: Path) -> None:
        put(pc.files / "a.png", b"x")
        stop = threading.Event()
        with Sftp(pc.client, pc.identity) as sftp:
            first = copy_of(pc, tmp_path)
            assert [first.look(sftp, stop) for _ in range(2)] == [0, 1]
            (tmp_path / "input/scans/a.png").unlink()
            again = copy_of(pc, tmp_path)  # after a restart
            assert [again.look(sftp, stop) for _ in range(3)] == [0, 0, 0]
            put(pc.files / "a.png", b"another", 1_800_000_009)
            assert [again.look(sftp, stop) for _ in range(2)] == [0, 1]

    def test_links_are_not_followed(self, pc: Device, tmp_path: Path) -> None:
        put(tmp_path / "secret.png", b"secret")
        (pc.files / "link.png").symlink_to(tmp_path / "secret.png")
        (pc.files / "folder").symlink_to(tmp_path)
        copy, stop = copy_of(pc, tmp_path), threading.Event()
        with Sftp(pc.client, pc.identity) as sftp:
            assert [copy.look(sftp, stop) for _ in range(2)] == [0, 0]

    def test_a_full_disk_stops_the_copy_and_leaves_no_part(
        self, pc: Device, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        put(pc.files / "a.png", b"x")
        copy, stop = copy_of(pc, tmp_path), threading.Event()
        monkeypatch.setattr("src.clients.fetch.shutil.disk_usage", lambda _path: MagicMock(free=5))
        with Sftp(pc.client, pc.identity) as sftp:
            copy.look(sftp, stop)
            with pytest.raises(OSError, match="no room"):
                copy.look(sftp, stop)
        assert [path for path in (tmp_path / "input").rglob("*") if path.is_file()] == []

    def test_a_device_that_was_away_is_read_again(
        self, pc: Device, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("src.clients.fetch.LOOK_SECONDS", 0.05)
        monkeypatch.setattr("src.clients.fetch._LONGEST_WAIT", 0.2)
        clients = Clients({"line_pc": pc.client}, {"scans": RemoteFolder("scans", "line_pc", str(pc.files))})
        data = pc.identity.parents[1]
        fetcher = ClientFetcher(clients, {"scans": tmp_path / "scans"}, {"scans": {".png"}}, data)
        put(pc.files / "a.png", b"x")
        fetcher.start()
        try:
            wait_for(tmp_path / "scans/a.png")
            pc.stop()
            time.sleep(0.3)
            put(pc.files / "b.png", b"y")
            pc.start()
            wait_for(tmp_path / "scans/b.png")
        finally:
            fetcher.stop()


def wait_for(path: Path) -> None:
    for _ in range(200):
        if path.exists():
            return
        time.sleep(0.05)
    pytest.fail(f"{path} did not arrive")


def test_an_answer_nobody_expected_ends_neither_the_others_nor_the_pipeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("src.clients.fetch.LOOK_SECONDS", 0.01)
    clients = Clients({"a": Client("a", "10.0.0.1", "x", KEY)}, {"scans": RemoteFolder("scans", "a", "/x")})
    connect = MagicMock(side_effect=KeyError(999))
    fetcher = ClientFetcher(clients, {"scans": tmp_path}, {"scans": set()}, tmp_path, connect=connect)
    fetcher.start()
    for _ in range(100):
        if connect.call_count > 2:
            break
        time.sleep(0.02)
    assert connect.call_count > 2  # it goes on trying
    assert fetcher._threads[0].is_alive()
    fetcher.stop()


@pytest.mark.parametrize(
    "name",
    ["", ".", "..", "../x.png", "/etc/x.png", "a/b.png", "a\\b.png", "a\nb.png", "a\x00.png", "x" * 300, "\udcff.png"],
)
def test_a_name_from_another_device_cannot_lead_out_of_the_folder(name: str) -> None:
    assert not _is_plain(name)


def test_ordinary_names_are_kept() -> None:
    assert all(_is_plain(name) for name in ("a b.png", "größe.png", "-rf.png", ".hidden.png"))


class TestConfiguration:
    def test_the_shipped_file_has_no_clients(self) -> None:
        assert load_clients(Path("src/config/clients.toml")) == Clients({}, {})

    def test_clients_and_folders_are_read(self, tmp_path: Path) -> None:
        file = tmp_path / "clients.toml"
        file.write_text(
            f'[client.line_pc]\naddress = "192.168.1.30"\nuser = "camera"\nhost_key = "{KEY}"\n'
            '[folder.scans]\nclient = "line_pc"\npath = "/home/camera/scans"\n'
        )
        found = load_clients(file)
        assert found.clients["line_pc"] == Client("line_pc", "192.168.1.30", "camera", KEY, 22)
        assert found.folders["scans"] == RemoteFolder("scans", "line_pc", "/home/camera/scans")

    @pytest.mark.parametrize(
        ("change", "reason"),
        [
            ({"address": "-oProxyCommand=touch /tmp/x"}, "is no address"),
            ({"address": "a b"}, "is no address"),
            ({"address": ""}, "is no address"),
            ({"address": "fe80::1%x\nother ssh-ed25519 AAAA"}, "is no address"),
            ({"address": "10.0.0.1%a b"}, "is no address"),
            ({"user": "-x"}, "name of a user"),
            ({"user": ""}, "name of a user"),
            ({"port": 0}, "port"),
            ({"port": True}, "port"),
            ({"port": "22"}, "port"),
            ({"host_key": "x"}, "host key"),
            ({"host_key": KEY + "\nother ssh-rsa AAAA"}, "host key"),
            ({"name": "A"}, "name of a client"),
        ],
    )
    def test_nothing_can_be_taken_for_an_option_of_ssh(self, change: dict, reason: str) -> None:
        values = {"name": "a", "address": "10.0.0.1", "user": "x", "host_key": KEY}
        with pytest.raises(ClientsError, match=reason):
            Client(**{**values, **change})

    def test_addresses_and_names_are_accepted(self) -> None:
        for address in ("192.168.1.30", "fd00::1", "fe80::1%eth0", "line-pc", "line-pc.local"):
            Client("a", address, "x", KEY)

    @pytest.mark.parametrize("path", ["", " ", "a\nb"])
    def test_a_path_has_to_be_one(self, path: str) -> None:
        with pytest.raises(ClientsError):
            RemoteFolder("a", "b", path)


@needs_sshd
def test_from_adding_a_device_to_its_files(pc: Device, tmp_path: Path) -> None:
    """The way of a developer: add the device, let Tapline in, watch a folder, stop again."""
    shutil.copytree("src/config", tmp_path / "src/config", ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    root, journal = tmp_path / "src/config", Journal(Store(tmp_path / "data/dashboard.db"))
    folders = Folders(tmp_path, SettingsEditor(root, journal), tmp_path / "data")
    eve = Caller("eve", Role.DEVELOPER)
    before = (root / "clients.toml").read_text()

    folders.add_client("line_pc", "127.0.0.1", pc.client.user, pc.client.port, eve, "The camera is there")
    assert folders.check("line_pc").message.startswith("line_pc does not know the key of Tapline")
    line = folders.public_key()
    assert line.startswith("restrict,command=")
    known = pc.authorized.read_text()
    pc.authorized.write_text(line + "\n")
    try:
        assert folders.check("line_pc").message == "Connected"
        put(pc.files / "a.png", b"x")
        folders.watch(str(pc.files), "blob_detection", eve, "New camera", "line_pc")

        found = review(root)
        assert found.problems == []
        folder = found.folders[-1]
        assert (folder.key, folder.client, folder.remote_path) == ("line_pc_scans", "line_pc", str(pc.files))
        assert found.clients[0].fingerprint == fingerprint(pc.client.host_key)
        assert folders.check("line_pc").message == f"Connected. {pc.files}: 1 files"
        clients = load_clients(root / "clients.toml")
        with Sftp(clients.clients["line_pc"], tmp_path / "data/ssh/id_ed25519") as sftp:
            assert b"".join(sftp.read(str(pc.files / "a.png"))) == b"x"  # also with a key that may only read
    finally:
        pc.authorized.write_text(known)

    with pytest.raises(RefusedError, match="still used"):
        folders.remove_client("line_pc", eve, "x")
    folders.stop("line_pc_scans", eve, "x")
    folders.remove_client("line_pc", eve, "x")
    assert (root / "clients.toml").read_text() == before
    assert review(root).problems == []
    assert {entry.actor for entry in journal.entries(kinds=("setting",))} == {"eve"}


def test_a_folder_of_a_client_needs_its_entry(tmp_path: Path) -> None:
    shutil.copytree("src/config", tmp_path / "config", ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    (tmp_path / "config/clients.toml").write_text(
        f'[client.pc]\naddress = "10.0.0.1"\nuser = "x"\nhost_key = "{KEY}"\n[folder.scans]\n'
        'client = "pc"\npath = "/x"\n'
    )
    [problem] = review(tmp_path / "config").problems
    assert problem.message == "The folder scans of the client pc is missing under [directories]"


def test_the_demo_connects_to_nothing(tmp_path: Path) -> None:
    folders = Folders(tmp_path, MagicMock(), tmp_path, allow_clients=False)
    for act in (
        folders.public_key,
        lambda: folders.check("x"),
        lambda: folders.add_client("x", "10.0.0.1", "x", 22, MagicMock(), ""),
        lambda: folders.watch("/x", "blob_detection", MagicMock(), "", "x"),
    ):
        with pytest.raises(RefusedError, match="demo"):
            act()
    assert not (tmp_path / "ssh").exists()


def test_nobody_without_the_role_makes_the_server_connect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    connect = MagicMock()
    monkeypatch.setattr("src.setup.folders.host_key_of", connect)
    editor = SettingsEditor(tmp_path / "src/config", Journal(Store(tmp_path / "data/x.db")))
    with pytest.raises(ValueError, match="may not"):
        Folders(tmp_path, editor, tmp_path).add_client("x", "10.0.0.1", "x", 22, Caller("ed", Role.EDITOR), "")
    connect.assert_not_called()


@needs_sshd
class TestOneBadEntry:
    """It is left out, and everything else arrives."""

    def look_twice(self, pc: Device, tmp_path: Path) -> set[str]:
        copy, stop = copy_of(pc, tmp_path), threading.Event()
        with Sftp(pc.client, pc.identity) as sftp:
            for _ in range(2):
                copy.look(sftp, stop)
        here = tmp_path / "input/scans"
        return {str(path.relative_to(here)) for path in here.rglob("*") if path.is_file()}

    @pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
    def test_a_file_or_a_folder_nobody_may_read(self, pc: Device, tmp_path: Path) -> None:
        put(pc.files / "a.png", b"secret")
        put(pc.files / "b.png", b"fine", 1_800_000_005)
        put(pc.files / "closed/c.png", b"x")
        (pc.files / "a.png").chmod(0)
        (pc.files / "closed").chmod(0)
        try:
            assert self.look_twice(pc, tmp_path) == {"b.png"}
        finally:
            (pc.files / "closed").chmod(0o700)

    def test_a_file_where_there_is_a_folder_here(self, pc: Device, tmp_path: Path) -> None:
        (tmp_path / "input/scans/a.png/x").mkdir(parents=True)
        put(pc.files / "a.png", b"x")
        put(pc.files / "b.png", b"fine", 1_800_000_005)
        assert self.look_twice(pc, tmp_path) == {"b.png"}


@needs_sshd
def test_a_disk_that_is_gone_for_a_moment_brings_nothing_back(
    pc: Device, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    put(pc.files / "a.png", b"x")
    copy, stop = copy_of(pc, tmp_path), threading.Event()
    with Sftp(pc.client, pc.identity) as sftp:
        assert [copy.look(sftp, stop) for _ in range(2)] == [0, 1]
        (tmp_path / "input/scans/a.png").unlink()
        (pc.files / "a.png").rename(pc.files / "a.away")
        copy.look(sftp, stop)
        copy = copy_of(pc, tmp_path)  # a restart in between
        copy.look(sftp, stop)
        (pc.files / "a.away").rename(pc.files / "a.png")
        assert [copy.look(sftp, stop) for _ in range(3)] == [0, 0, 0]

        (pc.files / "a.png").unlink()
        copy.look(sftp, stop)
        monkeypatch.setattr("src.clients.fetch._FORGET_SECONDS", -1)
        copy.look(sftp, stop)
        assert "a.png" not in (tmp_path / "data/clients/scans.json").read_text()


FAKE_SSH = """#!{python}
import os, struct, sys, time
def take(n):
    data = b""
    while len(data) < n:
        block = os.read(0, n - len(data))
        if not block: sys.exit()
        data += block
    return data
def send(kind, content): os.write(1, struct.pack(">IB", len(content) + 1, kind) + content)
def text(content): return struct.pack(">I", len(content)) + content
def request():
    size, kind = struct.unpack(">IB", take(5)); body = take(size - 1)
    return kind, body[:4]
request(); send(2, struct.pack(">I", 3))
mode = "{mode}"
if mode == "loud":
    for _ in range(400): os.write(2, b"x" * 65536)
while True:
    kind, number = request()
    if kind in (3, 11): send(102, number + text(b"h")); continue
    if kind == 4: send(101, number + struct.pack(">I", 0) + text(b"") + text(b"")); continue
    if mode == "silent": time.sleep(60)
    if mode == "wrong": send(103, struct.pack(">I", 999999) + text(b"x"))
    elif mode == "empty": send(104 if kind == 12 else 103, number + struct.pack(">I", 0))
    elif mode == "endless" and kind == 12:
        entry = text(b"a.png") + text(b"") + struct.pack(">I", 0)
        send(104, number + struct.pack(">I", 1000) + entry * 1000)
    elif mode == "loud": send(101, number + struct.pack(">I", 1) + text(b"") + text(b""))
"""


@pytest.fixture
def hostile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Return hostile(mode): a connection to a device that answers in a bad way."""

    def connect(mode: str, seconds: float | None = None) -> Sftp:
        program = tmp_path / "bin/ssh"
        program.parent.mkdir(exist_ok=True)
        program.write_text(FAKE_SSH.replace("{python}", sys.executable).replace("{mode}", mode))
        program.chmod(0o755)
        monkeypatch.setenv("PATH", f"{program.parent}:{os.environ['PATH']}")
        return Sftp(Client("pc", "10.0.0.1", "x", KEY), tmp_path / "key", seconds)

    return connect


@pytest.mark.parametrize(
    ("mode", "reason"),
    [
        ("wrong", "something else"),
        ("empty", "never ends|something else"),
        ("endless", "entries"),
        ("silent", "does not answer"),
    ],
)
def test_a_hostile_device_is_left_and_not_waited_for(hostile, mode: str, reason: str, monkeypatch) -> None:
    monkeypatch.setattr("src.clients.ssh._ANSWER_SECONDS", 1.0)
    start = time.monotonic()
    with hostile(mode) as sftp, pytest.raises(ConnectionFailedError, match=reason):
        sftp.look_into("/x")
    if mode != "endless":
        with hostile(mode) as sftp, pytest.raises(ConnectionFailedError, match=reason):
            b"".join(sftp.read("/x"))
    assert time.monotonic() - start < 12


def test_a_device_that_shouts_does_not_fill_the_disk_or_the_memory(hostile) -> None:
    with hostile("loud") as sftp:
        assert sftp.look_into("/x") == []
        assert len(sftp._errors) == 4000


def test_a_check_ends_in_time(hostile) -> None:
    start = time.monotonic()
    with hostile("silent", seconds=1.5) as sftp, pytest.raises(ConnectionFailedError):
        sftp.look_into("/x")
    assert time.monotonic() - start < 6


def test_the_own_key_is_made_once_and_needs_only_its_private_part(tmp_path: Path) -> None:
    found: list[str] = []
    threads = [threading.Thread(target=lambda: found.append(Identity(tmp_path).public())) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(found) == 6
    assert len(set(found)) == 1
    (tmp_path / "ssh/id_ed25519.pub").unlink()
    assert Identity(tmp_path).public() == found[0]
    assert (tmp_path / "ssh/id_ed25519").stat().st_mode & 0o777 == 0o600


def test_a_cut_host_key_is_a_problem_and_no_crash(tmp_path: Path) -> None:
    shutil.copytree("src/config", tmp_path / "config", ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    (tmp_path / "config/clients.toml").write_text(
        '[client.pc]\naddress = "10.0.0.1"\nuser = "x"\nhost_key = "ssh-ed25519 AAAAC"\n'
    )
    [problem] = review(tmp_path / "config").problems
    assert (problem.file, problem.message) == ("clients.toml", "The host key of pc is missing or wrong")
