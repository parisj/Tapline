"""Commands that look after the setup.

pixi run check-setup                                     is everything right?
pixi run new-processor part_size --folder input/parts    a new processor that works, ready to be changed
pixi run watch-folder input/line2 --processor blob_detection
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from src.setup.extend import CONFIG, RefusedError, new_processor, watch_folder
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
    arguments = parser.parse_args(argv)

    if arguments.command == "check":
        return check()
    try:
        if arguments.command == "new":
            written = new_processor(arguments.name, arguments.folder)
            steps = [f"Write your measurement in src/algorithms/{arguments.name}.py", "pixi run check-setup"]
        else:
            written = watch_folder(arguments.folder, arguments.processor)
            steps = ["pixi run check-setup"]
    except RefusedError as error:
        _complain(f"{error}. Nothing was changed.")
        return 1
    _report(written, [*steps, "Restart the pipeline and the dashboard"])
    return 0


def check() -> int:
    """Print the folders with their processors, and everything that is wrong."""
    found = review(CONFIG)
    for folder in found.folders:
        settings = f"{CONFIG}/{folder.file}" if folder.file else ""
        missing = "" if Path(folder.path).is_dir() else "  (this folder does not exist yet)"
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


def _report(written: list[Path], steps: list[str]) -> None:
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
