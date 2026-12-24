"""What the README shows is what the code does."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from src.algorithms.base import Processor
from src.algorithms.registry import ProcessorRegistry
from src.dispatch.routes import build_dispatch_plans, load_routes_toml
from src.workers.offload import ExecutionContext, LocalWorkerStrategy

README = Path("README.md").read_text(encoding="utf-8")


def block(language: str, containing: str) -> str:
    """The code block of the README in this language that contains the text."""
    blocks = re.findall(rf"```{language}\n(.*?)```", README, re.DOTALL)
    return next(text for text in blocks if containing in text)


@pytest.fixture
def example() -> type[Processor]:
    namespace: dict[str, object] = {}
    exec(block("python", "(Processor)"), namespace)  # noqa: S102  the README is part of this repository
    return next(
        value
        for value in namespace.values()
        if isinstance(value, type) and issubclass(value, Processor) and value is not Processor
    )


def test_the_example_processor_runs_as_written(example: type[Processor], tmp_path: Path) -> None:
    (tmp_path / "algorithms").mkdir()
    (tmp_path / "algorithms/brightness.toml").write_text(block("toml", "dark_below"))
    (tmp_path / "routes.toml").write_text(
        '[route.x]\nalgorithm = "brightness"\nversion = "1.0.0"\nsettings = "algorithms/brightness.toml"\n'
    )
    registry = ProcessorRegistry()
    registry.register("brightness", "1.0.0", example)
    [plan] = build_dispatch_plans(
        load_routes_toml(tmp_path / "routes.toml", config_root=tmp_path),
        registry=registry,
    ).values()
    image = cv2.imencode(".png", np.full((20, 30), 40, np.uint8))[1].tobytes()

    execution = LocalWorkerStrategy().execute(
        ExecutionContext(
            job=SimpleNamespace(task_id="t"), algo=plan.processor, settings=dict(plan.settings), image_bytes=image
        ),
    )

    assert execution.error is None
    assert {name: measured.value for name, measured in execution.result.metrics.items()} == {
        "brightness": 40.0,
        "is_dark": True,
    }
    [artifact] = execution.result.artifacts
    assert cv2.imdecode(np.frombuffer(artifact.data, np.uint8), cv2.IMREAD_COLOR).shape == (20, 30, 3)


def test_every_command_exists() -> None:
    tasks = tomllib.loads(Path("pixi.toml").read_text(encoding="utf-8"))
    known = {*tasks["tasks"], *tasks["feature"]["ui"]["tasks"]}

    named = set(re.findall(r"pixi run (?:-e ui )?([a-z][\w-]+)", README))

    assert named
    assert named <= known


def test_every_local_link_and_image_exists() -> None:
    targets = re.findall(r'\]\(([^)#]+)|(?:src|srcset|href)="([^"#]+)"', README)
    local = {path for pair in targets for path in pair if path and not path.startswith("http")}

    assert {path for path in local if not Path(path).exists()} == set()
