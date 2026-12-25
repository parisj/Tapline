"""The files that came: found by processor, state, name and time."""

from __future__ import annotations

import math
from dataclasses import asdict
from typing import TYPE_CHECKING, cast

from flask import Blueprint, Response, current_app, jsonify, request

from src.visualization.constants import DEFAULT_TASK_LIMIT, MAX_TASK_LIMIT
from src.visualization.routes.errors import failure_response
from src.visualization.services.file_history import STATES
from src.visualization.services.thumbnails import SIDES

if TYPE_CHECKING:
    from src.visualization.services.file_history import FileHistory
    from src.visualization.services.originals import Originals

FILES_KEY = "tapline.files"
ORIGINALS_KEY = "tapline.originals"

FlaskResponse = Response | tuple[Response, int]

files_bp = Blueprint("files", __name__, url_prefix="/api/files")


def _history() -> FileHistory | None:
    """Return the history. The application puts it into ``app.extensions`` once the storage has answered."""
    return cast("FileHistory | None", current_app.extensions.get(FILES_KEY))


def _not_yet() -> FlaskResponse:
    return jsonify({"error": "Storage service not initialized"}), 503


def _seconds(name: str) -> float | None:
    text = request.args.get(name)
    if text is None:
        return None
    value = float(text)
    if not math.isfinite(value):
        msg = f"{name} is not a time"
        raise ValueError(msg)
    return value


@files_bp.get("")
def list_files() -> FlaskResponse:
    """List files, the newest first.

    Query parameters:
        processor, folder (the key of a station), state (waiting, running, done or failed), search (a part of the name)
        since, until: seconds since 1970, without the start and with the end
        limit: at most this many (default 50, max 200)
    """
    history = _history()
    if history is None:
        return _not_yet()
    state = request.args.get("state")
    try:
        limit = int(request.args.get("limit", DEFAULT_TASK_LIMIT))
        since, until = _seconds("since"), _seconds("until")
    except ValueError:
        return jsonify({"error": "limit, since and until are numbers"}), 400
    if limit < 1 or (state and state not in STATES):
        return jsonify({"error": f"limit is at least 1, and state one of {', '.join(STATES)}"}), 400
    try:
        found = history.find(
            processor=request.args.get("processor"),
            folder=request.args.get("folder"),
            state=state,
            text=request.args.get("search", ""),
            since=since,
            until=until,
            limit=min(limit, MAX_TASK_LIMIT),
        )
    except Exception as error:
        return failure_response(error, "list files")
    return jsonify(asdict(found))


@files_bp.get("/latest")
def list_latest_files() -> FlaskResponse:
    """Return the newest file of every processor."""
    history = _history()
    if history is None:
        return _not_yet()
    try:
        return jsonify(asdict(history.latest()))
    except Exception as error:
        return failure_response(error, "list the latest files")


@files_bp.get("/<task_id>")
def get_file(task_id: str) -> FlaskResponse:
    """Return one file with what it left behind."""
    history = _history()
    if history is None:
        return _not_yet()
    try:
        file = history.get(task_id)
    except Exception as error:
        return failure_response(error, "read a file")
    return jsonify(file) if file else (jsonify({"error": "This file is not in the newest part of the history"}), 404)


@files_bp.get("/<task_id>/preview")
def get_preview(task_id: str) -> FlaskResponse:
    """Return what can be drawn of a file that is no picture. 404 when it is gone, changed, or of an unknown kind."""
    originals = cast("Originals | None", current_app.extensions.get(ORIGINALS_KEY))
    if originals is None:
        return _not_yet()
    try:
        found = originals.preview(task_id)
    except Exception as error:
        return failure_response(error, "read a preview")
    if found is None:
        return jsonify({"error": "There is no preview of this file"}), 404
    response = jsonify(found)
    response.headers["Cache-Control"] = "private, max-age=3600"  # A task belongs to one content.
    return response


@files_bp.get("/<task_id>/picture")
def get_picture(task_id: str) -> FlaskResponse:
    """Return the file itself as a picture, ``size`` small, medium or large. 404 when it is gone or changed."""
    originals = cast("Originals | None", current_app.extensions.get(ORIGINALS_KEY))
    if originals is None:
        return _not_yet()
    side = SIDES.get(request.args.get("size", "large"))
    if side is None:
        return jsonify({"error": f"size is one of {', '.join(SIDES)}"}), 400
    try:
        picture = originals.picture(task_id, side)
    except Exception as error:
        return failure_response(error, "read a picture")
    if picture is None:
        return jsonify({"error": "There is no picture of this file any more"}), 404
    response = Response(picture, mimetype="image/webp")
    response.headers["Cache-Control"] = "private, max-age=3600"  # A task belongs to one content.
    return response
