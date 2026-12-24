"""Adds and changes processors from the dashboard and from Claude: checked first, then written and logged as one change.

Whoever can do this can run code on the machine, as the user of the dashboard and of the pipeline. It needs the role
developer, and has to be switched on with DASHBOARD_ALLOW_CODE.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from src.algorithms import registry
from src.algorithms.settings import Setting, find_contradictions, find_problems, flatten
from src.dispatch.routes import load_routes_toml
from src.setup.edit import fingerprint_of, set_value
from src.setup.extend import (
    CONFIG,
    REGISTRY,
    Module,
    Plan,
    RefusedError,
    check_name,
    example,
    new_processor,
    planned,
    settings_text,
)
from src.setup.folders import inside

if TYPE_CHECKING:
    from pathlib import Path

    from src.access.accounts import Caller
    from src.setup.edit import SettingsEditor
    from src.setup.trial import Trials


@dataclass(frozen=True)
class Source:
    """The code of a processor as it is now. The fingerprint has to come back with a change."""

    name: str
    version: str
    file: str
    code: str
    fingerprint: str


class ProcessorCode:
    """Reads, adds and changes the code of processors."""

    def __init__(self, project: Path, editor: SettingsEditor, trials: Trials, *, is_enabled: bool) -> None:
        self._project = project
        self._editor = editor
        self._trials = trials
        self.is_enabled = is_enabled

    def require_enabled(self) -> None:
        """Raise when code cannot be written here."""
        if not self.is_enabled:
            msg = "Writing code is switched off. Set DASHBOARD_ALLOW_CODE=true where the dashboard runs to switch it on"
            raise RefusedError(msg)

    def read(self, name: str) -> Source:
        """Return the code of a processor."""
        version, location = self._location(name)
        file = location.partition(":")[0].replace(".", "/") + ".py"
        try:
            content = (self._project / file).read_bytes()
        except OSError as error:
            msg = f"{file} cannot be read"
            raise RefusedError(msg) from error
        return Source(name, version, file, content.decode(), fingerprint_of(content))

    def try_out(self, name: str, code: str, caller: Caller) -> None:
        """Allow code that is not saved to run, and log it before it does: it can do something and then fail."""
        self.require_enabled()
        if any(name == known for known, _ in registry.PROCESSORS):
            now = self.read(name).code
        else:
            check_name(name, self._project)
            now = ""
        self._editor.log_run(name, code, now, caller)

    def create(self, name: str, folder: str, code: str | None, caller: Caller, reason: str) -> Module:
        """Add a processor that watches a folder. Without code it is an example that works."""
        self.require_enabled()
        check_name(name, self._project)
        inside(folder, self._project)
        if code is not None:
            self.try_out(name, code, caller)
        module = self._trials.check(name, code) if code is not None else example(name)
        self._editor.write(
            lambda: planned(new_processor, name, inside(folder, self._project), module, self._project), caller, reason
        )
        registry.forget_loaded(f"src.algorithms.{name}")
        return module

    def change(self, name: str, code: str, fingerprint: str, caller: Caller, reason: str) -> dict[str, Any]:
        """Replace the code of a processor. Version, routes and settings files follow when they have to."""
        self.require_enabled()
        self._same(name, fingerprint)
        self.try_out(name, code, caller)
        module = self._trials.check(name, code)
        written: list[str] = []

        def plan() -> Plan:
            now = self._same(name, fingerprint)  # again: checking the code took a while
            if code == now.code:
                msg = "The code is the same"
                raise RefusedError(msg)
            files = {now.file: code, **self._registration(name, now.version, module), **self._settings(name, module)}
            written.extend(files)
            return Plan(files)

        self._editor.write(plan, caller, reason)
        registry.forget_loaded(written[0].removesuffix(".py").replace("/", "."))
        return {"version": module.version, "files": written}

    def _same(self, name: str, fingerprint: str) -> Source:
        now = self.read(name)
        if fingerprint != now.fingerprint:
            msg = f"The code was changed meanwhile. Read it again: its fingerprint is {now.fingerprint}"
            raise RefusedError(msg)
        return now

    @staticmethod
    def _location(name: str) -> tuple[str, str]:
        found = [(version, place) for (known, version), place in registry.PROCESSORS.items() if known == name]
        if not found:
            msg = f"There is no processor {name}. Known are {', '.join(known for known, _ in registry.PROCESSORS)}"
            raise RefusedError(msg)
        return found[-1]

    def _registration(self, name: str, version: str, module: Module) -> dict[str, str]:
        """Return the registry and the routes for another version or another name of the class."""
        text = (self._project / REGISTRY).read_text(encoding="utf-8")
        _, location = self._location(name)
        old = f'("{name}", "{version}"): "{location}"'
        new = f'("{name}", "{module.version}"): "{location.partition(":")[0]}:{module.class_name}"'
        if old == new:
            return {}
        if text.count(old) != 1:
            msg = f"{REGISTRY} does not look as expected. Change the version there by hand"
            raise RefusedError(msg)
        files = {str(REGISTRY): text.replace(old, new)}
        if version != module.version:
            path = CONFIG / "routes.toml"
            routes = (self._project / path).read_text(encoding="utf-8")
            for key, route in self._routes().items():
                if (route.algorithm, route.version) == (name, version):
                    routes = set_value(routes, f"route.{key}.version", module.version)
            files[str(path)] = routes
        return files

    def _settings(self, name: str, module: Module) -> dict[str, str]:
        """Return new settings files where the old ones do not fit the code any more. Values that fit stay."""
        files: dict[str, str] = {}
        for route in self._routes().values():
            if route.algorithm != name or not module.settings:
                continue
            if find_problems(module.settings, route.settings):
                path = posixpath.normpath(str(CONFIG / route.settings_relpath))
                files[path] = settings_text(name, module.version, module.settings, _fitting(module.settings, route))
        return files

    def _routes(self) -> dict[str, Any]:
        return load_routes_toml(self._project / CONFIG / "routes.toml", config_root=self._project / CONFIG)


def _fitting(declared: tuple[Setting, ...], route: Any) -> dict[str, Any]:  # noqa: ANN401  a loaded route
    given = flatten(route.settings)
    fitting = {s.name: given[s.name] for s in declared if s.name in given and not s.problem(given[s.name])}
    wrong = find_contradictions(declared, fitting)
    partners = {s.at_most for s in declared if s.name in wrong}
    return {name: value for name, value in fitting.items() if name not in wrong.keys() | partners}
