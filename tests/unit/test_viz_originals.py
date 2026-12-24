"""The picture of a file as it came. Shown only while the file is still the one that was processed."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest
from flask import Flask

from src.audit.log import AuditLog
from src.domain.events import EventEnvelope, EventType
from src.visualization.routes.files import FILES_KEY, ORIGINALS_KEY, files_bp
from src.visualization.services.file_history import FileHistory
from src.visualization.services.originals import Originals
from src.visualization.services.thumbnails import SIDES
from tools.demo import DemoStorage

PNG: bytes = cv2.imencode(".png", np.full((800, 1600, 3), 90, np.uint8))[1].tobytes()


def app_with(folder: Path, path: Path, content: bytes) -> Flask:
    storage: Any = DemoStorage(reachable=True)
    log = AuditLog.open(storage)
    payload = {
        "task_id": "t1",
        "directory_key": "parts",
        "path": str(path),
        "fingerprint": "f",
        "file_hash": hashlib.sha256(content).hexdigest(),
    }
    log.add(0, 0, EventEnvelope.create(EventType.TASK_CREATED, "s", payload).to_json().encode())
    log.save()
    app = Flask(__name__)
    app.register_blueprint(files_bp)
    history = FileHistory(storage, {})
    app.extensions[FILES_KEY] = history
    app.extensions[ORIGINALS_KEY] = Originals(history, {"parts": folder})
    return app


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    folder = tmp_path / "parts"
    folder.mkdir()
    return folder


@pytest.mark.parametrize(("size", "width"), SIDES.items())
def test_a_file_that_is_still_there_has_a_picture(folder: Path, size: str, width: int) -> None:
    (folder / "a.png").write_bytes(PNG)

    answer = app_with(folder, folder / "a.png", PNG).test_client().get(f"/api/files/t1/picture?size={size}")

    assert (answer.status_code, answer.mimetype) == (200, "image/webp")
    assert cv2.imdecode(np.frombuffer(answer.data, np.uint8), cv2.IMREAD_COLOR).shape[1] == min(width, 1600)
    assert "private" in answer.headers["Cache-Control"]


def test_a_file_with_another_content_is_not_shown_as_the_one_that_was_processed(folder: Path) -> None:
    (folder / "a.png").write_bytes(PNG)

    assert app_with(folder, folder / "a.png", b"other").test_client().get("/api/files/t1/picture").status_code == 404


def test_a_file_that_was_moved_away_has_no_picture(folder: Path) -> None:
    assert app_with(folder, folder / "a.png", PNG).test_client().get("/api/files/t1/picture").status_code == 404


def test_nothing_outside_of_the_folder_is_ever_read(folder: Path, tmp_path: Path) -> None:
    (tmp_path / "secret.png").write_bytes(PNG)
    (folder / "link.png").symlink_to(tmp_path / "secret.png")

    for path in (tmp_path / "secret.png", folder / "../secret.png", folder / "link.png"):
        assert app_with(folder, path, PNG).test_client().get("/api/files/t1/picture").status_code == 404


def test_a_file_that_is_no_picture_has_none(folder: Path) -> None:
    (folder / "a.png").write_bytes(b"text")

    assert app_with(folder, folder / "a.png", b"text").test_client().get("/api/files/t1/picture").status_code == 404


def test_an_unknown_file_or_size_is_refused(folder: Path) -> None:
    client = app_with(folder, folder / "a.png", PNG).test_client()

    assert client.get("/api/files/t2/picture").status_code == 404
    assert client.get("/api/files/t1/picture?size=huge").status_code == 400
