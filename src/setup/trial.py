"""Tries processors before anything is changed: whether code works, and what other settings or other code would measure.

Everything runs in a process of its own (``probe.py``), one at a time.
"""

from __future__ import annotations

import contextlib
import json
import os
import select
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Collection, Mapping
from pathlib import Path
from statistics import fmean, stdev
from typing import Any, BinaryIO, cast

from src.algorithms import registry
from src.algorithms.settings import Setting, find_contradictions, find_problems, is_secret
from src.config.loader import load_runtime_config
from src.dispatch.endings import takes
from src.dispatch.routes import load_routes_toml
from src.setup.extend import CONFIG, Module, RefusedError
from src.setup.review import review

MAX_FILES = 20
MAX_IMAGES = 3
MAX_CODE = 100_000
_SECONDS = 60
_LONGEST_ANSWER = 8 * 1024**2
_REPOSITORY = Path(__file__).resolve().parents[2]
_ENVIRONMENT = ("PATH", "LANG", "LD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES", "TAPLINE_USE_GPU")


class Trials:
    """Runs processors of a project on files that are already in their folders."""

    def __init__(self, project: Path) -> None:
        self._project = project
        self._code = project if (project / "src/setup").is_dir() else _REPOSITORY
        self._free = threading.Lock()

    def check(self, name: str, code: str) -> Module:
        """Load code that is not saved yet, and return what is needed to register it."""
        if len(code) > MAX_CODE:
            msg = f"The code is longer than {MAX_CODE:,} characters"
            raise RefusedError(msg)
        found = self._ask({"name": name, "code": code})
        if not found["description"]:
            msg = "The processor needs a description: one sentence that says what it measures"
            raise RefusedError(msg)
        return Module(code, found["class_name"], str(found["version"]), tuple(map(_setting, found["settings"])))

    def evaluate(
        self,
        name: str,
        *,
        folder: str | None = None,
        changes: Mapping[str, Any] | None = None,
        code: str | None = None,
        count: int = 5,
        images: int = 0,
    ) -> dict[str, Any]:
        """Run a processor on the newest files of its folder: as it is, and with other settings or other code."""
        for setting, value in (changes or {}).items():
            if not isinstance(value, bool | int | float | str) and not _is_list_of_texts(value):
                msg = f"The value of {setting[:80]} must be a number, a text, true, false or a list of texts"
                raise RefusedError(msg)
        key, path, settings, version = self._folder(name, folder)
        files = self._newest(path, min(max(count, 1), MAX_FILES), self._endings(key))
        asked = {"files": [str(file) for file in files], "images": min(max(images, 0), MAX_IMAGES)}
        changed = _with(settings, changes or {})
        now = {**asked, "location": registry.PROCESSORS[name, version], "settings": settings}
        answer: dict[str, Any] = {"processor": name, "folder": key, "files": [file.name for file in files]}
        if code is None and not changes:
            return {**answer, "now": _summary(self._ask(now)), "changed": None}
        if changes:
            self._check_changes(name, key, changes, code, changed)
        what = {"name": name, "code": code} if code is not None else {"location": registry.PROCESSORS[name, version]}
        return {
            **answer,
            "now": _summary(self._ask({**now, "images": 0})),
            "changed": _summary(self._ask({**asked, **what, "settings": changed})),
        }

    def _folder(self, name: str, folder: str | None) -> tuple[str, Path, dict[str, Any], str]:
        config = self._project / CONFIG
        try:
            routes = load_routes_toml(config / "routes.toml", config_root=config)
            directories = load_runtime_config(config / "pipeline.toml").directories
        except (OSError, ValueError) as error:
            msg = f"The settings cannot be read: {error}"
            raise RefusedError(msg) from error
        own = [key for key, route in routes.items() if route.algorithm == name and key in directories]
        if not own:
            msg = f"No folder uses {name}, so there are no files to try it with"
            raise RefusedError(msg)
        key = folder or own[0]
        if key not in own:
            msg = f"{name} does not watch the folder {key}. It watches {', '.join(own)}"
            raise RefusedError(msg)
        return key, self._project / directories[key], dict(routes[key].settings), routes[key].version

    def _endings(self, key: str) -> list[str]:
        """Return the endings of the files the pipeline would take from a folder."""
        return next(folder.endings for folder in review(self._project / CONFIG).folders if folder.key == key)

    def _newest(self, folder: Path, count: int, endings: Collection[str]) -> list[Path]:
        root = folder.resolve()
        if not root.is_dir():
            msg = f"The folder {folder.name} does not exist on the machine of the dashboard"
            raise RefusedError(msg)
        files = []
        for path in root.rglob("*"):
            with contextlib.suppress(OSError):  # moved away while it is looked at
                if takes(path.name, endings) and path.is_file() and path.resolve().is_relative_to(root):
                    files.append((path.stat().st_mtime, path))
        if not files:
            msg = f"There are no files in the folder {folder.name} to try it with"
            raise RefusedError(msg)
        return [path for _, path in sorted(files, reverse=True)[:count]]

    def _check_changes(
        self, name: str, key: str, changes: Mapping[str, Any], code: str | None, together: dict[str, Any]
    ) -> None:
        if code is not None:
            declared = {setting.name: setting for setting in self.check(name, code).settings}
        else:
            folder = next(folder for folder in review(self._project / CONFIG).folders if folder.key == key)
            declared = {value.name: value.rule for value in folder.settings if value.rule}
        for setting, value in changes.items():
            if setting not in declared or is_secret(setting, value):
                msg = f"{setting} is no setting that can be changed here"
                raise RefusedError(msg)
            problems = find_problems([declared[setting]], {setting: value})
            if problems:
                raise RefusedError(problems[0])
        for problem in find_contradictions(tuple(declared.values()), together).values():
            raise RefusedError(problem)

    def _ask(self, request: dict[str, Any]) -> dict[str, Any]:
        """Ask the other process, and end it with everything it started when it takes too long."""
        if not self._free.acquire(blocking=False):
            msg = "Something else is being tried at the moment. Try again in a minute"
            raise RefusedError(msg)
        try:
            environment = {name: os.environ[name] for name in _ENVIRONMENT if name in os.environ}
            process = subprocess.Popen(
                [sys.executable, "-m", "src.setup.probe"],
                cwd=self._code,
                env={**environment, "PYTHONDONTWRITEBYTECODE": "1", "HOME": "/nonexistent"},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                output = _talk(process, json.dumps(request).encode())
            finally:
                _end(process)
        finally:
            self._free.release()
        try:
            answer: dict[str, Any] = json.loads(output)
        except ValueError as error:
            msg = "The process ended without an answer. It may have used too much memory or time"
            raise RefusedError(msg) from error
        if "error" in answer:
            raise RefusedError(answer["error"])
        return answer


def _talk(process: subprocess.Popen[bytes], request: bytes) -> bytes:
    """Send the request and return the answer, unless it takes too long or is too large."""
    until = time.monotonic() + _SECONDS
    stdin, stdout = cast("BinaryIO", process.stdin), cast("BinaryIO", process.stdout)
    with contextlib.suppress(BrokenPipeError):
        stdin.write(request)
        stdin.close()
    answer = bytearray()
    while True:
        ready, _, _ = select.select([stdout], [], [], max(0.0, until - time.monotonic()))
        if not ready:
            msg = f"This took longer than {_SECONDS} seconds and was stopped"
            raise RefusedError(msg)
        block = os.read(stdout.fileno(), 65536)
        if not block:
            return bytes(answer)
        answer += block
        if len(answer) > _LONGEST_ANSWER:
            msg = "The processor returns too much to be compared. Measurements are numbers and short texts"
            raise RefusedError(msg)


def _is_list_of_texts(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _end(process: subprocess.Popen[bytes]) -> None:
    """Also end what the code has started itself."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()
    for pipe in (process.stdin, process.stdout):
        with contextlib.suppress(OSError):
            cast("BinaryIO", pipe).close()


def _setting(values: dict[str, Any]) -> Setting:
    is_list = values.pop("is_list")
    if not isinstance(values["default"], bool | int | float | str | list) or not isinstance(values["name"], str):
        msg = f"The default of the setting {values['name']} must be a number, a text, True, False or a tuple of texts"
        raise RefusedError(msg)
    return Setting(
        **{
            **values,
            "default": tuple(cast("list[str]", values["default"])) if is_list else values["default"],
            "choices": tuple(values["choices"]),
            "words": tuple(values["words"]),
        }
    )


def _with(settings: Mapping[str, Any], changes: Mapping[str, Any]) -> dict[str, Any]:
    """Return settings with some values changed. Dots in a name stand for sections."""
    result: dict[str, Any] = {key: _with(v, {}) if isinstance(v, dict) else v for key, v in settings.items()}
    for name, value in changes.items():
        *sections, key = name.split(".")
        place = result
        for section in sections:
            place = place.setdefault(section, {})
        place[key] = value
    return result


def _summary(answer: dict[str, Any]) -> dict[str, Any]:
    """Sum up what was measured on all files, and keep the first pictures."""
    files = answer["files"]
    done = [file for file in files if "error" not in file]
    names = dict.fromkeys(name for file in done for name in file["metrics"])
    return {
        "ms_per_file": round(fmean(file["ms"] for file in done), 2) if done else None,
        "failed": [{"file": file["file"], "error": file["error"]} for file in files if "error" in file],
        "metrics": {name: _sum_up([file["metrics"].get(name) for file in done]) for name in names},
        "artifacts": sorted({artifact["name"] for file in done for artifact in file["artifacts"]}),
        "images": [{"file": file["file"], **file["image"]} for file in done if (file.get("image") or {}).get("png")],
    }


def _sum_up(values: list[Any]) -> dict[str, Any]:
    known = [value for value in values if value is not None]
    if known and all(isinstance(value, bool) for value in known):
        return {"count": len(known), "share": fmean(known)}
    if known and all(isinstance(value, int | float) and not isinstance(value, bool) for value in known):
        spread = {"std": round(stdev(known), 6)} if len(known) > 1 else {}
        return {"count": len(known), "mean": round(fmean(known), 6), "min": min(known), "max": max(known), **spread}
    if known and all(isinstance(value, str) for value in known):
        return {"count": len(known), "values": dict(Counter(known).most_common(5))}
    return {"count": len(known)}
