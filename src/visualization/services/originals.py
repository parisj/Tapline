"""The picture of a file as it lies in its folder.

Only the processors that draw something store a picture, and one that failed stores nothing. The file itself is mostly
still in its folder, when the dashboard runs on the same machine as the pipeline. The same rules as for a worker apply:
it has to be inside of the folder, and have the content it was processed with.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.visualization.services.thumbnails import MAX_SIDE, thumbnail
from src.workers.input_file import FileChangedError, OutsideFolderError, path_in_folder, require_published_content

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from src.visualization.services.file_history import FileHistory

SMALL = MAX_SIDE
LARGE = 1440
_MOST_BYTES = 200 * 1024**2


class Originals:
    """Reads files that were processed."""

    def __init__(self, history: FileHistory, directories: Mapping[str, Path]) -> None:
        self._history = history
        self._directories = directories

    def picture(self, task_id: str, side: int) -> bytes | None:
        """Return the file as a WebP of at most this many pixels per side, or None when it cannot be shown."""
        task = self._history.task(task_id)
        if task is None or task.file_hash is None:  # Without a hash nobody knows whether it is the same file.
            return None
        try:
            path = path_in_folder(task, self._directories)
            if path.stat().st_size > _MOST_BYTES:
                return None
            content = path.read_bytes()
            require_published_content(task, content)
        except (OutsideFolderError, FileChangedError, OSError):  # moved, replaced, or on another machine
            return None
        return thumbnail(content, side)
