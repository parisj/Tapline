"""What is configured, and whether the running pipeline uses it."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from src.setup.review import Folder, Review, fingerprint, review

if TYPE_CHECKING:
    from pathlib import Path

    from src.visualization.services.prometheus_service import PrometheusService


class SetupService:
    """Reads the files again for every question, so that a change is seen without a restart of the dashboard."""

    def __init__(self, root: Path, prometheus: PrometheusService) -> None:
        self._root = root
        self._prometheus = prometheus
        self._folders: list[Folder] = []

    def folders(self) -> list[Folder]:
        """Return the watched folders that have a processor. While a file is broken, the last ones that were right."""
        self._keep_folders(review(self._root))
        return self._folders

    def describe(self) -> dict[str, Any]:
        """Return the setup with everything wrong about it.

        ``state`` is ``applied`` when the pipeline runs with these files, ``changed`` when it started with others,
        ``invalid`` when it could not start with them, and ``unknown`` when it does not say.
        """
        found = review(self._root)
        self._keep_folders(found)
        return {"root": "src/config", "state": self._state(found), **asdict(found)}

    def _keep_folders(self, found: Review) -> None:
        routed = [folder for folder in found.folders if folder.processor]
        if not found.problems or not self._folders:
            self._folders = routed

    def _state(self, found: Review) -> str:
        if found.problems:
            return "invalid"
        result = self._prometheus.query("tapline_config_info")
        if not result.success or result.data.get("status") != "success":
            return "unknown"
        running = {row["metric"].get("fingerprint") for row in result.data["data"]["result"]}
        if not running:
            return "unknown"
        return "applied" if running == {fingerprint(self._root)} else "changed"
