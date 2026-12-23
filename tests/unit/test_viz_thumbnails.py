"""Previews are small, and only made of images."""

from __future__ import annotations

from unittest.mock import MagicMock

import cv2
import numpy as np
import pytest
from flask import Flask

from src.visualization.routes.artifacts import artifacts_bp, init_blueprint
from src.visualization.services.thumbnails import MAX_SIDE, thumbnail


def png(width: int, height: int) -> bytes:
    return cv2.imencode(".png", np.full((height, width, 3), 90, np.uint8))[1].tobytes()


@pytest.mark.parametrize(
    ("size", "expected"),
    [((1440, 720), (MAX_SIDE, MAX_SIDE // 2)), ((100, 80), (100, 80)), ((5000, 2), (MAX_SIDE, 1))],
)
def test_image_is_scaled_down_and_never_up(size: tuple[int, int], expected: tuple[int, int]) -> None:
    small = thumbnail(png(*size))

    assert small is not None
    height, width = cv2.imdecode(np.frombuffer(small, np.uint8), cv2.IMREAD_COLOR).shape[:2]
    assert (width, height) == expected


@pytest.mark.parametrize("data", [b"", b"<svg/>", png(20, 20)[:30]])
def test_anything_else_has_no_preview(data: bytes) -> None:
    assert thumbnail(data) is None


@pytest.mark.parametrize(("stored", "status"), [(png(20, 20), 200), (b"{}", 415), (FileNotFoundError(), 404)])
def test_endpoint(stored: bytes | Exception, status: int) -> None:
    storage = MagicMock()
    storage.retrieve_by_key.side_effect = [stored]
    init_blueprint(storage, None, None)
    app = Flask(__name__)
    app.register_blueprint(artifacts_bp)

    response = app.test_client().get("/api/thumbnail/artifacts/ab/cd/hash")

    init_blueprint(None, None, None)
    assert response.status_code == status
    if status == 200:
        assert response.mimetype == "image/webp"
        assert "immutable" in response.headers["Cache-Control"]
