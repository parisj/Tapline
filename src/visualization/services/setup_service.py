"""What is configured, and whether the running pipeline uses it."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from src.setup.review import Folder, Review, SettingValue, fingerprint, review

if TYPE_CHECKING:
    from pathlib import Path

    from src.setup.general import GeneralValue
    from src.visualization.services.prometheus_service import PrometheusService


def _with_limits(value: SettingValue | GeneralValue) -> dict[str, Any]:
    """Describe a setting. ``limits`` is missing when it cannot be changed in the dashboard."""
    shown = asdict(value)
    del shown["rule"]
    return {**shown, "limits": value.rule.limits() if value.rule else None}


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
        answer = {"root": "src/config", "state": self._state(found), **asdict(found)}
        for folder, shown in zip(found.folders, answer["folders"], strict=True):
            shown["settings"] = [_with_limits(value) for value in folder.settings]
        for processor, shown in zip(found.processors, answer["processors"], strict=True):
            shown["settings"] = [_with_limits(value) for value in processor.settings]
        answer["general"] = [_with_limits(value) for value in found.general]
        is_up = self.clients_up() if found.clients else {}
        for client in answer["clients"]:
            client["is_up"] = is_up.get(client["name"])  # None: nobody says
        return answer

    def _keep_folders(self, found: Review) -> None:
        routed = [folder for folder in found.folders if folder.processor]
        if not found.problems or not self._folders:
            self._folders = routed

    def clients_up(self) -> dict[str, bool]:
        """Return which other devices could be read at the last look. One nobody asked is missing."""
        result = self._prometheus.query("tapline_client_up")
        if not result.success or result.data.get("status") != "success":
            return {}
        return {row["metric"].get("client", ""): row["value"][1] == "1" for row in result.data["data"]["result"]}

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
