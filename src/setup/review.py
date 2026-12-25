"""Reads the whole setup: folders, processors, their settings, and everything that is wrong with them.

The pipeline refuses to start with a wrong setup, ``pixi run check-setup`` prints it, and the dashboard shows it.
"""

from __future__ import annotations

import hashlib
import json
import os
import tomllib
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from src.algorithms.registry import ProcessorRegistry, build_default_registry
from src.algorithms.settings import HIDDEN, Setting, find_problems, flatten, has_secret_name, is_secret, read
from src.clients.config import FILE as CLIENTS
from src.clients.config import Clients, load_clients
from src.clients.ssh import fingerprint as host_key_fingerprint
from src.config.loader import ConfigError, load_runtime_config
from src.dispatch.endings import endings_of
from src.dispatch.routes import RoutesConfigError, load_route, load_routes_toml
from src.setup.general import GENERAL, GeneralValue

if TYPE_CHECKING:
    from pathlib import Path

    from src.algorithms.base import Processor
    from src.dispatch.routes import LoadedRoute

PIPELINE = "pipeline.toml"
ROUTES = "routes.toml"
_NOT_FOR_THE_PIPELINE = {"dashboard.toml"}


class SetupError(ValueError):
    """The setup is wrong. The message names everything that has to be fixed."""


@dataclass(frozen=True)
class Problem:
    """Something wrong, and the file to fix it in, relative to the configuration."""

    file: str
    message: str


@dataclass(frozen=True)
class SettingValue:
    """A setting as the processor will get it. Without a declaration there is no default and no meaning."""

    name: str
    value: Any
    default: Any = None
    meaning: str = ""
    rule: Setting | None = None  # what the value may be; without one it cannot be changed in the dashboard


@dataclass(frozen=True)
class Folder:
    """A watched folder with its processor. Without a valid route there is no processor."""

    key: str
    path: str
    processor: str | None = None
    version: str | None = None
    file: str | None = None
    settings: list[SettingValue] = field(default_factory=list)
    client: str | None = None  # the device it is on; then ``path`` is where the copies are
    remote_path: str | None = None
    endings: list[str] = field(default_factory=list)  # of the files that are processed
    leading: str = ""  # the measurement that stands for the processor


@dataclass(frozen=True)
class KnownClient:
    """Another device, and the folders that are watched there."""

    name: str
    address: str
    port: int
    user: str
    fingerprint: str
    folders: list[str]


@dataclass(frozen=True)
class AvailableProcessor:
    """A processor that is registered, whether it is used or not."""

    name: str
    version: str
    description: str
    folders: list[str]
    settings: list[SettingValue]  # with their defaults


@dataclass(frozen=True)
class Review:
    """The setup as the files describe it now. Notes are worth knowing but do not stop anything."""

    folders: list[Folder]
    processors: list[AvailableProcessor]
    clients: list[KnownClient]
    general: list[GeneralValue]
    problems: list[Problem]
    notes: list[Problem]


def review(root: Path, registry: ProcessorRegistry | None = None) -> Review:
    """Read the setup below ``root`` and collect everything wrong with it instead of stopping at the first problem."""
    return _Reader(root, registry or build_default_registry()).read()


def require_valid(root: Path) -> None:
    """Raise when the pipeline could not work with this setup.

    Raises:
        SetupError: With one line per problem

    """
    problems = review(root).problems
    if problems:
        lines = "".join(f"\n  {problem.file}: {problem.message}" for problem in problems)
        msg = f"The setup in {root} is wrong:{lines}"
        raise SetupError(msg)


def fingerprint(root: Path) -> str:
    """Return a short text that changes when a setting of the pipeline does, but not with comments or secrets.

    The pipeline publishes the fingerprint it started with, so that the dashboard can tell whether the files were
    changed since. Raises when a file cannot be read.
    """
    routes = load_routes_toml(root / ROUTES, config_root=root)
    general = [path.name for path in root.glob("*.toml") if path.name not in _NOT_FOR_THE_PIPELINE]
    used = {route.settings_relpath for route in routes.values()}
    documents = {file: _without_secrets(_load(root / file)) for file in (*general, *used)}
    return hashlib.sha256(json.dumps(documents, sort_keys=True, default=str).encode()).hexdigest()[:12]


class _Reader:
    def __init__(self, root: Path, registry: ProcessorRegistry) -> None:
        self._root = root
        self._registry = registry
        self._problems: list[Problem] = []
        self._notes: list[Problem] = []
        self._usual_endings: list[str] = []

    def read(self) -> Review:
        paths = self._paths()
        routes = self._routes()
        clients = self._clients()
        folders = [self._on_client(self._folder(key, path, routes), clients) for key, path in (paths or {}).items()]
        if paths is not None:
            for key in (routes or {}).keys() - paths.keys():
                self._notes.append(
                    Problem(ROUTES, f"[route.{key}] is not used: {PIPELINE} has no folder {key}"),
                )
            for folder in clients.folders.values():
                if folder.key not in paths:
                    text = f"The folder {folder.key} of the client {folder.client} is missing under [directories]"
                    self._problems.append(Problem(PIPELINE, text))
        known = [
            KnownClient(
                client.name,
                client.address,
                client.port,
                client.user,
                host_key_fingerprint(client.host_key),
                [folder.key for folder in clients.folders.values() if folder.client == client.name],
            )
            for client in clients.clients.values()
        ]
        return Review(folders, self._processors(folders), known, self._general(), self._problems, self._notes)

    def _clients(self) -> Clients:
        try:
            return load_clients(self._root / CLIENTS)
        except ValueError as error:
            self._problem(CLIENTS, error)
            return Clients({}, {})

    @staticmethod
    def _on_client(folder: Folder, clients: Clients) -> Folder:
        remote = clients.folders.get(folder.key)
        return replace(folder, client=remote.client, remote_path=remote.path) if remote else folder

    def _paths(self) -> dict[str, str] | None:
        try:
            runtime = load_runtime_config(self._root / PIPELINE)
        except (OSError, ConfigError, ValueError) as error:
            self._problem(PIPELINE, error)
            return None
        self._usual_endings = runtime.endings
        return {key: str(path) for key, path in runtime.directories.items()}

    def _routes(self) -> dict[str, object] | None:
        try:
            table = _load(self._root / ROUTES).get("route", {})
        except (OSError, ValueError) as error:
            self._problem(ROUTES, error)
            return None
        return table if isinstance(table, dict) else {}

    def _folder(self, key: str, path: str, routes: dict[str, object] | None) -> Folder:
        if routes is None:
            return Folder(key, path)
        if key not in routes:
            self._problems.append(Problem(ROUTES, f"The folder {key} has no processor: [route.{key}] is missing"))
            return Folder(key, path)
        route = self._route(key, routes[key])
        if route is None:
            return Folder(key, path)
        processor = self._processor(route)
        declared = processor.settings if processor else ()
        if declared:
            for problem in find_problems(declared, route.settings):
                found = Problem(route.settings_relpath, problem)
                if found not in self._problems:  # Two folders can share a file.
                    self._problems.append(found)
        return Folder(
            key,
            path,
            route.algorithm,
            route.version,
            route.settings_relpath,
            _values(declared, route.settings),
            endings=sorted(endings_of(route, processor.files if processor else (), self._usual_endings)),
            leading=processor.leading if processor else "",
        )

    def _route(self, key: str, entry: object) -> LoadedRoute | None:
        settings = entry.get("settings") if isinstance(entry, dict) else None
        if isinstance(settings, str) and settings.strip():
            # A problem of the settings file belongs to that file and not to the route.
            try:
                _load(self._root / settings.strip())
            except (OSError, ValueError) as error:
                self._problem(settings.strip(), error)
                return None
        try:
            return load_route(key, entry, self._root)
        except RoutesConfigError as error:
            self._problem(ROUTES, error)
            return None

    def _processor(self, route: LoadedRoute) -> Processor | None:
        where = f"[route.{route.directory_key}]"
        wanted = f"{route.algorithm} {route.version}"
        try:
            return self._registry.create(route.algorithm, route.version)
        except KeyError:
            versions = " or ".join(version for name, version in self._registry.known() if name == route.algorithm)
            others = f". Its version is {versions}" if versions else ""
            self._problems.append(Problem(ROUTES, f"{where}: there is no processor {wanted}{others}"))
        except Exception as error:  # The module is someone's own code and can fail in any way.
            self._problems.append(Problem(ROUTES, f"{where}: {wanted} cannot be loaded: {error}"))
        return None

    def _processors(self, folders: list[Folder]) -> list[AvailableProcessor]:
        found = []
        for name, version in self._registry.known():
            used = [folder.key for folder in folders if (folder.processor, folder.version) == (name, version)]
            try:
                processor = self._registry.create(name, version)
                description, settings = processor.description, _values(processor.settings, {})
            except Exception as error:  # As above. It matters only when a folder uses it, which is reported there.
                description, settings = f"Cannot be loaded: {error}", []
            found.append(AvailableProcessor(name, version, description, used, settings))
        return found

    def _general(self) -> list[GeneralValue]:
        documents: dict[str, dict[str, Any]] = {}
        for file in dict.fromkeys(setting.file for setting in GENERAL):
            try:
                documents[file] = flatten(_load(self._root / file))
            except (OSError, ValueError) as error:
                if file != PIPELINE:  # Reported already.
                    self._problem(file, error)
        return [setting.read(documents[setting.file], os.environ) for setting in GENERAL if setting.file in documents]

    def _problem(self, file: str, error: Exception) -> None:
        self._problems.append(Problem(file, "The file does not exist" if _is_missing(error) else str(error)))


def _is_missing(error: Exception) -> bool:
    return isinstance(error, FileNotFoundError)


def _values(declared: tuple[Any, ...], settings: Any) -> list[SettingValue]:  # noqa: ANN401
    if not declared:
        return [
            SettingValue(name, HIDDEN if is_secret(name, value) else value, rule=_rule(name, value))
            for name, value in flatten(settings).items()
        ]
    given = flatten(settings)
    # A value of the wrong type is shown as it is in the file; it is reported as a problem as well.
    right = {s.name: given[s.name] for s in declared if s.name in given and not s.problem(given[s.name])}
    values = read(declared, right) | {s.name: given[s.name] for s in declared if s.name in given.keys() - right.keys()}
    return [_shown(s, values[s.name]) for s in declared]


def _shown(setting: Setting, value: object) -> SettingValue:
    is_hidden = is_secret(setting.name, value)
    rule = None if is_hidden or setting.only_in_file or has_secret_name(setting.name) else setting
    return SettingValue(setting.name, HIDDEN if is_hidden else value, setting.default, setting.meaning, rule)


def _rule(name: str, value: object) -> Setting | None:
    """Let a number nobody declared stay a number. A text could name a file or an address, so it is not for everyone."""
    if has_secret_name(name) or not isinstance(value, bool | int | float):
        return None
    return Setting(name, value, "")


def _load(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _without_secrets(document: dict[str, Any]) -> dict[str, Any]:
    return {
        key: _without_secrets(value) if isinstance(value, dict) else value
        for key, value in document.items()
        # An empty password counts too: setting one is no change of the settings.
        if isinstance(value, dict) or not is_secret(key, value or "x")
    }
