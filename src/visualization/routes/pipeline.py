"""Endpoints behind the overview, processor, setup and system pages."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, cast

from flask import Blueprint, Response, current_app, jsonify, request

from src.visualization.constants import validate_algorithm_name, validate_metric_name
from src.visualization.routes.errors import failure_response

if TYPE_CHECKING:
    from src.visualization.services.pipeline_stats import PipelineStats, ProcessorStats
    from src.visualization.services.setup_service import SetupService
    from src.visualization.services.signals import SignalService
    from src.visualization.services.status_service import StatusService

FlaskResponse = Response | tuple[Response, int]

EXTENSION_KEY = "tapline.pipeline"
DISCOVERY_KEY = "tapline.discovery"
RANGES = {"1h": 3600, "6h": 21600, "24h": 86400}

pipeline_bp = Blueprint("pipeline", __name__, url_prefix="/api")


@dataclass(frozen=True)
class PipelineServices:
    """What these endpoints need. The application puts it into ``app.extensions``."""

    stats: PipelineStats
    status: StatusService
    setup: SetupService
    signals: SignalService


def _services() -> PipelineServices:
    return cast("PipelineServices", current_app.extensions[EXTENSION_KEY])


def _range_seconds() -> int | None:
    return RANGES.get(request.args.get("range", "1h"))


def _bad_range() -> FlaskResponse:
    return jsonify({"error": f"Unknown range. Use one of: {', '.join(RANGES)}"}), 400


@pipeline_bp.get("/overview")
def overview() -> FlaskResponse:
    """Return task figures and a time series for the chosen range."""
    seconds = _range_seconds()
    if seconds is None:
        return _bad_range()
    answer = _services().stats.overview(seconds)
    return jsonify({**answer, "processors": _processors(answer["processors"])})


@pipeline_bp.get("/signals")
def signals() -> FlaskResponse:
    """Return every signal with its course, every folder, what needs somebody, and whether the machine keeps up."""
    seconds = _range_seconds()
    if seconds is None:
        return _bad_range()
    try:
        return jsonify(_services().signals.describe(seconds))
    except Exception as error:
        return failure_response(error, "describe the signals")


@pipeline_bp.get("/signals/values")
def signal_values() -> FlaskResponse:
    """Return a signal in every folder, with its value, its usual range and its course.

    Query parameters:
        processor, metric: which one; without a metric the one that stands for the processor
        group: only the folders below this one
        folder: only this one, with every metric that is measured there
        range: 1h, 6h or 24h
    """
    seconds = _range_seconds()
    if seconds is None:
        return _bad_range()
    metric, processor = request.args.get("metric"), request.args.get("processor")
    if (metric and not validate_metric_name(metric)) or (processor and not validate_algorithm_name(processor)):
        return jsonify({"error": "Invalid name"}), 400
    try:
        only = {name: request.args.get(name) or None for name in ("processor", "metric", "group", "folder")}
        return jsonify(_services().signals.values(seconds, **only))
    except Exception as error:
        return failure_response(error, "read a signal")


@pipeline_bp.get("/pipeline/names")
def names() -> FlaskResponse:
    """Return the configured processors in order. Asks no other service, so the page can start with it."""
    return jsonify({"names": list(dict.fromkeys(folder.processor for folder in _services().setup.folders()))})


@pipeline_bp.get("/setup")
def setup() -> FlaskResponse:
    """Return folders, processors and settings as the files have them, and whether the pipeline uses them."""
    return jsonify(_services().setup.describe())


@pipeline_bp.get("/status")
def status() -> FlaskResponse:
    """Return the state of every service."""
    return jsonify({"services": [asdict(service) for service in _services().status.check_all()]})


@pipeline_bp.get("/pipeline/processors")
def processors() -> FlaskResponse:
    """Return each configured processor with its directories and recorded results.

    The recorded results do not name the version, so versions of one processor share a row.
    """
    seconds = _range_seconds()
    if seconds is None:
        return _bad_range()
    stats = _services().stats.by_processor(seconds)
    return jsonify({"available": stats is not None, "processors": _processors(stats)})


def _processors(stats: dict[str, ProcessorStats] | None) -> list[dict[str, Any]]:
    """Join the configured processors with their results, and add those that worked but are no longer configured."""
    rows: dict[str, dict[str, Any]] = {}
    for folder in _services().setup.folders():
        name = str(folder.processor)
        row = rows.setdefault(name, {"name": name, "versions": [], "directories": [], **_figures(stats, name)})
        if folder.version not in row["versions"]:
            row["versions"].append(folder.version)
        path = f"{folder.client}:{folder.remote_path}" if folder.client else folder.path
        row["directories"].append({"key": folder.key, "path": path})
    for name in sorted((stats or {}).keys() - rows.keys()):
        rows[name] = {"name": name, "versions": [], "directories": [], **_figures(stats, name)}
    return list(rows.values())


def _figures(stats: dict[str, ProcessorStats] | None, name: str) -> dict[str, float | int | None]:
    if stats is None:
        return {"completed": None, "failed": None, "success_rate": None, "duration_ms": None}
    if name not in stats:
        return {"completed": 0, "failed": 0, "success_rate": None, "duration_ms": None}
    found = stats[name]
    return {
        "completed": found.completed,
        "failed": found.failed,
        "success_rate": found.success_rate,
        "duration_ms": found.duration_ms,
    }
