"""Endpoints behind the overview, processor and system pages."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, cast

from flask import Blueprint, Response, current_app, jsonify, request

if TYPE_CHECKING:
    from src.config.loader import RuntimeConfig
    from src.dispatch.routes import LoadedRoute
    from src.visualization.services.pipeline_stats import PipelineStats, ProcessorStats
    from src.visualization.services.status_service import StatusService

FlaskResponse = Response | tuple[Response, int]

EXTENSION_KEY = "tapline.pipeline"
RANGES = {"1h": 3600, "6h": 21600, "24h": 86400}

pipeline_bp = Blueprint("pipeline", __name__, url_prefix="/api")


@dataclass(frozen=True)
class PipelineServices:
    """What these endpoints need. The application puts it into ``app.extensions``."""

    stats: PipelineStats
    status: StatusService
    runtime: RuntimeConfig
    routes: dict[str, LoadedRoute]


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


@pipeline_bp.get("/pipeline/names")
def names() -> FlaskResponse:
    """Return the configured processors in order. Asks no other service, so the page can start with it."""
    services = _services()
    used = (services.routes[key].algorithm for key in services.runtime.directories if key in services.routes)
    return jsonify({"names": list(dict.fromkeys(used))})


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
    services = _services()
    rows: dict[str, dict[str, Any]] = {}
    for key, path in services.runtime.directories.items():
        route = services.routes.get(key)
        if route is None:
            continue
        row = rows.setdefault(
            route.algorithm,
            {"name": route.algorithm, "versions": [], "directories": [], **_figures(stats, route.algorithm)},
        )
        if route.version not in row["versions"]:
            row["versions"].append(route.version)
        row["directories"].append({"key": key, "path": str(path)})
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
