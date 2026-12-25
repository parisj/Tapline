from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from src.dispatch.dispatcher import DispatchPlan
from src.utils.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from src.algorithms.registry import ProcessorRegistry

logger = get_logger(__name__)

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib  # type: ignore[no-redef]


class RoutesConfigError(ValueError):
    pass


@dataclass(frozen=True)
class LoadedRoute:
    directory_key: str
    algorithm: str  # processor name from config
    version: str
    settings_relpath: str
    settings: Mapping[str, Any]
    files: tuple[str, ...] = ()  # endings of the files that are processed, when they differ from the processor's


def load_routes_toml(
    routes_path: Path,
    *,
    config_root: Path | None = None,
) -> dict[str, LoadedRoute]:
    routes_path = routes_path.resolve()
    root = (config_root or routes_path.parent).resolve()

    doc = _read_toml(routes_path, "routes.toml")
    route_table = doc.get("route")
    if not isinstance(route_table, dict) or not route_table:
        msg = "routes.toml must contain non-empty [route.*] sections."
        raise RoutesConfigError(msg)

    return {key: load_route(key, entry, root) for key, entry in route_table.items()}


def load_route(directory_key: str, entry: object, root: Path) -> LoadedRoute:
    """Read one route and its settings file."""
    where = f"[route.{directory_key}]"
    if not isinstance(entry, dict):
        msg = f"{where} must be a table."
        raise RoutesConfigError(msg)
    settings_rel = _require_str(entry, "settings", where)
    algorithm = _require_str(entry, "algorithm", where)
    version = _require_str(entry, "version", where)
    settings_path = (root / settings_rel).resolve()
    if not settings_path.exists():
        msg = f"Settings not found for {directory_key}: {settings_path}"
        raise RoutesConfigError(msg)
    return LoadedRoute(
        directory_key=directory_key,
        algorithm=algorithm,
        version=version,
        settings_relpath=settings_rel,
        settings=_read_toml(settings_path, f"settings for {directory_key}"),
        files=_endings(entry, where),
    )


def build_dispatch_plans(
    loaded_routes: Mapping[str, LoadedRoute],
    *,
    registry: ProcessorRegistry,
) -> dict[str, DispatchPlan]:
    """Convert LoadedRoute -> DispatchPlan by instantiating processors from registry."""
    plans: dict[str, DispatchPlan] = {}
    for key, lr in loaded_routes.items():
        processor = registry.create(lr.algorithm, lr.version)  # validates existence
        plans[key] = DispatchPlan(processor=processor, settings=lr.settings)
    return plans


def _endings(entry: Mapping[str, Any], where: str) -> tuple[str, ...]:
    """Read the endings of a route. Left out, those of its processor hold."""
    if "files" not in entry:
        return ()
    value = entry["files"]
    is_list = isinstance(value, list) and value and all(isinstance(item, str) for item in value)
    if not is_list or not all(item == "*" or re.fullmatch(r"\.[A-Za-z0-9]{1,10}", item) for item in value):
        msg = f'{where}: \'files\' must be a list of endings such as [".csv"], or ["*"] for every file.'
        raise RoutesConfigError(msg)
    return tuple(item.lower() for item in value)


def _read_toml(path: Path, what: str) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception as ex:
        msg = f"Invalid TOML in {what}: {path} :: {ex}"
        raise RoutesConfigError(msg) from ex


def _require_str(entry: Mapping[str, Any], key: str, where: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        msg = f"{where}: '{key}' must be a non-empty string."
        raise RoutesConfigError(msg)
    return value.strip()
