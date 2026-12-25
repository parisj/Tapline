"""Viewer for tables, texts and sound that a processor wrote."""

from __future__ import annotations

from typing import Any

from src.visualization.services.previews import preview
from src.visualization.viewers.base import ViewerResult

_TABLES = {"text/csv": ".csv", "text/tab-separated-values": ".tsv"}


class PreviewViewer:
    """Shows the beginning of a file, in the same way as that of a file that came in."""

    @property
    def viewer_type(self) -> str:
        """Name this viewer."""
        return "preview"

    def can_view(self, *, mime: str) -> bool:
        """Check if this is something that can be drawn."""
        return mime.partition(";")[0].startswith(("text/", "audio/"))

    def view(self, *, data: bytes, mime: str, metadata: dict[str, Any]) -> ViewerResult:
        """Return what the browser draws."""
        found = preview(_TABLES.get(mime.partition(";")[0], ""), data)
        if found is None:
            return ViewerResult(self.viewer_type, "error", None, error="There is no preview of this file")
        return ViewerResult(self.viewer_type, "preview", found)
