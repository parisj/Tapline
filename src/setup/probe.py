"""Runs the code of a processor in a process of its own. Started by ``trial.py``, never imported by the dashboard.

The process gets little time and memory, cannot write files, and does not inherit passwords from the environment. This
protects against mistakes. It is no prison: the code runs as the same user and can read what this user can read.
"""

from __future__ import annotations

import base64
import json
import math
import os
import resource
import sys
import time
import traceback
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Any

import cv2
import numpy as np

from src.algorithms.base import Processor
from src.domain.results import measurements_to_jsonable

_MEMORY = 8 * 1024**3
_CPU_SECONDS = 60
_EDGE = 640
_LINES = 12


def main() -> None:
    """Read a request from standard input and write the answer to where standard output was."""
    answer = os.dup(1)
    os.dup2(2, 1)  # What the code prints must not get into the answer.
    request = json.load(sys.stdin)
    resource.setrlimit(resource.RLIMIT_CPU, (_CPU_SECONDS, _CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_AS, (_MEMORY, _MEMORY))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        processor = _load(request)
        result = _run(processor, request) if "files" in request else _describe(processor)
    except BaseException as error:
        result = {"error": _explain(error)}
    with os.fdopen(answer, "w", encoding="utf-8") as output:
        json.dump(_plain(result), output)


def _load(request: dict[str, Any]) -> Processor:
    """Return the processor, from the project or from code that is not saved yet."""
    if request.get("code") is None:
        module, _, class_name = request["location"].partition(":")
        processor: Processor = getattr(import_module(module), class_name)()
        return processor
    name = request["name"]
    module = ModuleType(f"src.algorithms.{name}")
    module.__file__ = f"{name}.py"
    sys.modules[module.__name__] = module
    exec(compile(request["code"], f"{name}.py", "exec"), module.__dict__)  # noqa: S102  # nosec B102  its purpose
    own = [
        value
        for value in vars(module).values()
        if isinstance(value, type) and issubclass(value, Processor) and value.__module__ == module.__name__
    ]
    found = [processor for processor in (cls() for cls in dict.fromkeys(own)) if processor.name == name]
    if len(found) != 1:
        msg = f'The code needs exactly one class that extends Processor and has name = "{name}"'
        raise ValueError(msg)
    return found[0]


def _describe(processor: Processor) -> dict[str, Any]:
    settings = [
        {**{key: getattr(s, key) for key in s.__dataclass_fields__}, "is_list": isinstance(s.default, tuple)}
        for s in processor.settings
    ]
    return {
        "class_name": type(processor).__name__,
        "version": processor.version,
        "description": processor.description,
        "settings": settings,
    }


def _run(processor: Processor, request: dict[str, Any]) -> dict[str, Any]:
    settings = request["settings"]
    processor.initialize(settings)
    files = []
    wanted = request.get("images", 0)
    for path in request["files"]:
        content = Path(path).read_bytes()
        start = time.perf_counter()
        try:
            result = processor.run(content, settings)
            done = {
                "ms": (time.perf_counter() - start) * 1000,
                "metrics": {name: m["value"] for name, m in measurements_to_jsonable(result.metrics or {}).items()},
                "artifacts": [
                    {"name": a.name, "mime": a.mime, "size": len(a.data or b"")} for a in result.artifacts or ()
                ],
            }
            for artifact in result.artifacts or ():
                if wanted and artifact.mime.startswith("image/") and artifact.data:
                    done["image"] = {"name": artifact.name, "png": _small(artifact.data)}
                    wanted -= 1
                    break
        except Exception as error:
            done = {"error": _explain(error)}
        files.append({"file": Path(path).name, **done})
    return {"files": files}


def _small(data: bytes) -> str | None:
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return None
    scale = min(1.0, _EDGE / max(image.shape[:2]))
    size = (max(1, round(image.shape[1] * scale)), max(1, round(image.shape[0] * scale)))
    return base64.b64encode(cv2.imencode(".png", cv2.resize(image, size))[1].tobytes()).decode()


def _explain(error: BaseException) -> str:
    """Return the error with the lines that led to it, without those of this file."""
    frames = [frame for frame in traceback.extract_tb(error.__traceback__) if frame.filename != __file__]
    lines = [f"{Path(frame.filename).name}, line {frame.lineno}, in {frame.name}" for frame in frames][-_LINES:]
    return "\n".join([f"{type(error).__name__}: {error}", *lines])[:4000]


def _plain(value: Any) -> Any:  # noqa: ANN401  a processor can return anything
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    if isinstance(value, np.generic):
        return _plain(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value if value is None or isinstance(value, bool | int | float | str) else str(value)[:200]


if __name__ == "__main__":
    main()
