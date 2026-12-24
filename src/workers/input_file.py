"""Whether a worker may read the file of a task. Anybody who can write to the topic can ask for any path."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

    from src.domain.tasks import Task


class OutsideFolderError(Exception):
    """The path of a task is not in the folder the task belongs to."""


class FileChangedError(Exception):
    """The file has another content than the one the task was published for."""


def path_in_folder(task: Task, directories: Mapping[str, Path]) -> Path:
    """Return where the file of a task really is, without links.

    Raises:
        OutsideFolderError: That is outside of the folder with the directory key of the task

    """
    folder = directories.get(task.directory_key)
    real = Path(task.path).resolve()
    if folder is None or not real.is_relative_to(folder.resolve()):
        msg = f"{task.path} is not in the folder of {task.directory_key}"
        raise OutsideFolderError(msg)
    return real


def require_published_content(task: Task, content: bytes) -> None:
    """Compare what was read with what was published. Older messages do not say what that was.

    Raises:
        FileChangedError: It is something else

    """
    if task.file_hash is not None and hashlib.sha256(content).hexdigest() != task.file_hash:
        msg = f"{task.path} has changed since the task was created. A new content gets a task of its own"
        raise FileChangedError(msg)
