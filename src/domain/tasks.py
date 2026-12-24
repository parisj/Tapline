from dataclasses import dataclass


@dataclass(frozen=True)
class Task:
    """A unit of work: a single file to be processed by one processor pipeline."""

    task_id: str
    directory_key: str
    path: str
    created_at_unix: float
    fingerprint: str  # Changes with path, size and time of the file
    file_hash: str | None = None  # SHA-256 of the content when it was found. Older messages have none


# Backwards compatibility alias (deprecated)
Job = Task
