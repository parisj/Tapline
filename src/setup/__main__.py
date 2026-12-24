"""Commands that look after the setup.

pixi run check-setup                                     is everything right?
pixi run new-processor part_size --folder input/parts    a new processor that works, ready to be changed
pixi run watch-folder input/line2 --processor blob_detection
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from src.access.store import data_directory
from src.clients.config import Client, ClientsError
from src.clients.ssh import ConnectionFailedError, Identity, fingerprint, host_key_of
from src.setup.extend import (
    CONFIG,
    Plan,
    RefusedError,
    add_client,
    check_name,
    example,
    new_processor,
    watch_folder,
    write,
)
from src.setup.review import review


def main(argv: list[str] | None = None) -> int:
    """Run one command and return its exit code."""
    parser = argparse.ArgumentParser(prog="setup", description="Look after the setup of Tapline.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="say whether the setup is right")
    new = commands.add_parser("new", help="create a processor and let it watch a folder")
    new.add_argument("name", help="small letters, digits and underscores")
    new.add_argument("--folder", required=True, help="folder it watches")
    watch = commands.add_parser("watch", help="let a processor watch one more folder")
    watch.add_argument("folder")
    watch.add_argument("--processor", required=True)
    watch.add_argument("--client", help="the device the folder is on; without it, it is on this machine")
    device = commands.add_parser("client", help="add another device, to watch folders there")
    device.add_argument("name", help="small letters, digits and underscores")
    device.add_argument("address", help="for example 192.168.1.30")
    device.add_argument("--user", required=True, help="user on the device who may read the folder")
    device.add_argument("--port", type=int, default=22)
    arguments = parser.parse_args(argv)

    if arguments.command == "check":
        return check()
    try:
        if arguments.command == "new":
            written = write(_new(arguments.name, arguments.folder))
            steps = [f"Write your measurement in src/algorithms/{arguments.name}.py", "pixi run check-setup"]
        elif arguments.command == "client":
            identity = Identity(data_directory())
            host_key = host_key_of(arguments.address, arguments.port)
            client = Client(arguments.name, arguments.address, arguments.user, host_key, arguments.port)
            written = write(add_client(client))
            _say(f"The device shows the key {fingerprint(host_key)}")
            line = f'restrict,command="internal-sftp -R" {identity.public()}'
            steps = [f"Add this line to ~/.ssh/authorized_keys of {arguments.user} on the device:\n     {line}"]
            steps.append(f"pixi run watch-folder <folder on the device> --processor <name> --client {arguments.name}")
        else:
            written = write(watch_folder(arguments.folder, arguments.processor, client=arguments.client))
            steps = ["pixi run check-setup"]
    except (RefusedError, ClientsError, ConnectionFailedError) as error:
        _complain(f"{error}. Nothing was changed.")
        return 1
    _report(written, [*steps, "Restart the pipeline and the dashboard"])
    return 0


def _new(name: str, folder: str) -> Plan:
    check_name(name)
    return new_processor(name, folder, example(name))


def check() -> int:
    """Print the folders with their processors, and everything that is wrong."""
    found = review(CONFIG)
    for folder in found.folders:
        settings = f"{CONFIG}/{folder.file}" if folder.file else ""
        origin = f"  (from {folder.client}: {folder.remote_path})" if folder.client else ""
        missing = origin if Path(folder.path).is_dir() else "  (this folder does not exist yet)"
        _say(f"{folder.path}  ->  {folder.processor or '?'} {folder.version or ''}  {settings}".rstrip() + missing)
    for note in found.notes:
        _say(f"Note: {note.message}")
    for problem in found.problems:
        _complain(f"{CONFIG}/{problem.file}: {problem.message}")
    if found.problems:
        _complain("The pipeline does not start with this setup.")
        return 1
    _say("The setup is right.")
    return 0


def _report(written: list[str], steps: list[str]) -> None:
    _say("Written:")
    for path in written:
        _say(f"  {path}")
    _say("Next:")
    for number, step in enumerate(steps, 1):
        _say(f"  {number}. {step}")


def _say(text: str) -> None:
    sys.stdout.write(f"{text}\n")


def _complain(text: str) -> None:
    sys.stderr.write(f"{text}\n")


if __name__ == "__main__":
    sys.exit(main())
