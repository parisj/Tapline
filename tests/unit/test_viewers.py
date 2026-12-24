"""Unit tests for artifact viewers.

Tests all viewer implementations for:
- MIME type matching
- Data rendering
- Error handling
"""

from __future__ import annotations

import io
import json
from typing import Any

import numpy as np
import pytest

from src.visualization.viewers.image_viewer import ImageViewer
from src.visualization.viewers.json_viewer import JSONViewer


class TestJSONViewer:
    """Tests for JSONViewer."""

    def test_viewer_type(self) -> None:
        viewer = JSONViewer()
        assert viewer.viewer_type == "json"

    def test_can_view_json(self) -> None:
        viewer = JSONViewer()
        assert viewer.can_view(mime="application/json")
        assert viewer.can_view(mime="text/json")

    def test_cannot_view_non_json(self) -> None:
        viewer = JSONViewer()
        assert not viewer.can_view(mime="image/png")

    def test_view_parses_json_object(self) -> None:
        viewer = JSONViewer()
        json_data = {"key": "value", "number": 42}
        data = json.dumps(json_data).encode("utf-8")

        result = viewer.view(
            data=data,
            mime="application/json",
            metadata={},
        )

        assert result.render_type == "json"
        assert result.error is None
        assert result.data == json_data
        assert result.metadata["keys"] == ["key", "number"]

    def test_view_parses_json_array(self) -> None:
        viewer = JSONViewer()
        json_data = [1, 2, 3, 4, 5]
        data = json.dumps(json_data).encode("utf-8")

        result = viewer.view(
            data=data,
            mime="application/json",
            metadata={},
        )

        assert result.render_type == "json"
        assert result.data == json_data
        assert result.metadata["item_count"] == 5

    def test_view_handles_invalid_json(self) -> None:
        viewer = JSONViewer()

        result = viewer.view(
            data=b"not valid json {",
            mime="application/json",
            metadata={},
        )

        assert result.render_type == "error"
        assert "Invalid JSON" in (result.error or "")

    def test_view_handles_invalid_encoding(self) -> None:
        viewer = JSONViewer()

        result = viewer.view(
            data=b"\xff\xfe",  # Invalid UTF-8
            mime="application/json",
            metadata={},
        )

        assert result.render_type == "error"


class TestImageViewer:
    """Tests for ImageViewer."""

    def test_viewer_type(self) -> None:
        viewer = ImageViewer()
        assert viewer.viewer_type == "image"

    def test_can_view_png(self) -> None:
        viewer = ImageViewer()
        assert viewer.can_view(mime="image/png")

    def test_can_view_jpeg(self) -> None:
        viewer = ImageViewer()
        assert viewer.can_view(mime="image/jpeg")
        assert viewer.can_view(mime="image/jpg")

    def test_cannot_view_non_image(self) -> None:
        viewer = ImageViewer()
        assert not viewer.can_view(mime="application/json")

    def test_view_encodes_base64(self) -> None:
        viewer = ImageViewer()
        # Minimal 1x1 PNG
        png_data = bytes(
            [
                0x89,
                0x50,
                0x4E,
                0x47,
                0x0D,
                0x0A,
                0x1A,
                0x0A,
                0x00,
                0x00,
                0x00,
                0x0D,
                0x49,
                0x48,
                0x44,
                0x52,
                0x00,
                0x00,
                0x00,
                0x01,
                0x00,
                0x00,
                0x00,
                0x01,
                0x08,
                0x02,
                0x00,
                0x00,
                0x00,
                0x90,
                0x77,
                0x53,
                0xDE,
            ],
        )

        result = viewer.view(
            data=png_data,
            mime="image/png",
            metadata={},
        )

        assert result.render_type == "image"
        assert result.error is None
        assert "data_uri" in result.data
        assert result.data["data_uri"].startswith("data:image/png;base64,")
        assert result.data["mime"] == "image/png"
        assert result.data["size_bytes"] == len(png_data)


class TestViewerIntegration:
    """Integration tests for the viewer system."""

    def test_all_viewers_follow_protocol(self) -> None:
        viewers = [
            JSONViewer(),
            ImageViewer(),
        ]

        for viewer in viewers:
            # Check protocol properties
            assert hasattr(viewer, "viewer_type")
            assert isinstance(viewer.viewer_type, str)

            # Check protocol methods
            assert hasattr(viewer, "can_view")
            assert hasattr(viewer, "view")

    def test_viewers_return_valid_results(self) -> None:
        from src.visualization.viewers.base import ViewerResult

        json_viewer = JSONViewer()
        result = json_viewer.view(
            data=b'{"test": true}',
            mime="application/json",
            metadata={"source": "test"},
        )

        assert isinstance(result, ViewerResult)
        assert result.viewer_type == "json"
        assert result.render_type in ("json", "image", "error")
