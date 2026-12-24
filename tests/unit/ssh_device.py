"""A real SSH server on this machine that plays another device."""

from __future__ import annotations

import getpass
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from src.clients.config import Client
from src.clients.ssh import Identity, host_key_of

SSHD = shutil.which("sshd") or shutil.which("sshd", path="/usr/sbin:/usr/local/sbin")


@dataclass
class Device:
    """What a test needs to know about the other device."""

    client: Client
    identity: Path
    files: Path
    authorized: Path
    config: Path
    server: subprocess.Popen[bytes]

    def stop(self) -> None:
        self.server.kill()
        self.server.wait()
        subprocess.run(["pkill", "-f", f"sshd.*{self.config}"], check=False)

    def start(self) -> None:
        self.server = start(self.config, self.client.port)


def start(config: Path, port: int) -> subprocess.Popen[bytes]:
    server = subprocess.Popen([str(SSHD), "-D", "-e", "-f", str(config)], stderr=subprocess.DEVNULL)
    for _ in range(100):
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return server
        time.sleep(0.05)
    msg = "sshd did not start"
    raise RuntimeError(msg)


def device(place: Path) -> Device:
    """Start a server that lets in the key of Tapline, as the user of the tests."""
    place.mkdir(parents=True, exist_ok=True)
    place.chmod(0o700)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(place / "host")], check=True)
    identity = Identity(place / "tapline")
    authorized = place / "authorized_keys"
    authorized.write_text(identity.public() + "\n")
    authorized.chmod(0o600)
    config = place / "sshd_config"
    config.write_text(
        f"Port {port}\nListenAddress 127.0.0.1\nHostKey {place / 'host'}\nAuthorizedKeysFile {authorized}\n"
        f"PidFile {place / 'pid'}\nUsePAM no\nPasswordAuthentication no\nKbdInteractiveAuthentication no\n"
        "StrictModes no\nSubsystem sftp internal-sftp\n",
    )
    files = place / "scans"
    files.mkdir()
    server = start(config, port)
    client = Client("line_pc", "127.0.0.1", getpass.getuser(), host_key_of("127.0.0.1", port), port)
    return Device(client, identity.path, files, authorized, config, server)
