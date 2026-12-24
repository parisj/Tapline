"""Processes files again on purpose.

pixi run reprocess blob_detection       every file in the folder with this key is processed once more
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from dotenv import load_dotenv

from src.access.store import data_directory
from src.config.loader import load_runtime_config
from src.ingest.memory import FILE, forget

PIPELINE = Path("src/config/pipeline.toml")


def main(argv: list[str] | None = None) -> int:
    """Forget what was processed in one folder, and return the exit code."""
    parser = argparse.ArgumentParser(prog="reprocess", description="Process the files of a folder again.")
    parser.add_argument("folder", help="key of the folder, as in [directories] of pipeline.toml")
    folder = parser.parse_args(argv).folder

    load_dotenv()
    watched = load_runtime_config(PIPELINE).directories
    if folder not in watched:
        return _complain(f"No folder has the key {folder}. There are: {', '.join(watched)}")
    path = data_directory() / FILE
    if not path.exists():
        return _complain(
            f"Nothing is remembered in {path}, so there is nothing to forget. If the pipeline runs with this data "
            "directory, restart it: it then processes every file in the folders",
        )
    try:
        count = forget(path, folder)
    except (sqlite3.Error, OSError, ValueError) as error:
        return _complain(
            f"{path} cannot be used: {error}. Nothing was changed. If it stays like this, restart the pipeline: it "
            "puts a broken file aside, and processes every file in the folders",
        )
    sys.stdout.write(
        f"Forgotten: {count:,} {'file' if count == 1 else 'files'} of {folder}.\n"
        f"What is in {watched[folder]} now is processed again: at once if the pipeline runs, or when it starts.\n"
    )
    return 0


def _complain(text: str) -> int:
    sys.stderr.write(f"{text}.\n")
    return 1


if __name__ == "__main__":
    sys.exit(main())
