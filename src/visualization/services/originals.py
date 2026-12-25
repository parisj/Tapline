"""A file as it lies in its folder: its picture, or what can be drawn of it.

Only the processors that draw something store a picture, and one that failed stores nothing. The file itself is mostly
still in its folder, when the dashboard runs on the same machine as the pipeline. The same rules as for a worker apply:
it has to be inside of the folder, and have the content it was processed with.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from src.visualization.services.previews import preview
from src.visualization.services.thumbnails import thumbnail
from src.workers.input_file import FileChangedError, OutsideFolderError, path_in_folder, require_published_content

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from src.visualization.services.file_history import FileHistory

_MOST_BYTES = 200 * 1024**2


class Originals:
    """Reads files that were processed."""

    def __init__(self, history: FileHistory, directories: Mapping[str, Path]) -> None:
        self._history = history
        self._directories = directories

    def picture(self, task_id: str, side: int) -> bytes | None:
        """Return the file as a WebP of at most this many pixels per side, or None when it cannot be shown."""
        content = self._content(task_id)
        return thumbnail(content, side) if content else None

    def preview(self, task_id: str) -> dict[str, Any] | None:
        """Return what can be drawn of a file that is no picture, or None when it cannot be shown."""
        content = self._content(task_id)
        file = self._history.get(task_id) if content else None
        return preview(file["name"] or "", content, file["error"]) if content and file else None

    def _content(self, task_id: str) -> bytes | None:
        """Return the bytes of a file, or None when they are gone or are not those that were processed."""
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
        return content
