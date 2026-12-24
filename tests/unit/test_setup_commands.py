"""pixi run new-processor, watch-folder and check-setup"""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import pytest

from src.config.loader import load_runtime_config
from src.dispatch.routes import load_routes_toml
from src.setup.__main__ import main
from src.setup.review import review


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of the parts of the repository the commands change."""
    for part in ("src/config", "src/algorithms"):
        shutil.copytree(part, tmp_path / part, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def everything(root: Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_a_new_processor_is_complete_and_runs(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["new", "part_size", "--folder", "input/parts"]) == 0

    assert (project / "input/parts").is_dir()
    assert load_runtime_config(Path("src/config/pipeline.toml")).directories["part_size"] == Path("input/parts")
    route = load_routes_toml(Path("src/config/routes.toml"))["part_size"]
    assert (route.algorithm, route.version) == ("part_size", "1.0.0")
    assert '("part_size", "1.0.0"): "src.algorithms.part_size:PartSize",' in Path(
        "src/algorithms/registry.py",
    ).read_text(encoding="utf-8")

    spec = importlib.util.spec_from_file_location("part_size", "src/algorithms/part_size.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    processor = module.PartSize()
    result = processor.run(b"x" * 2048, dict(route.settings))
    assert result.metrics["size_kb"].value == 2.0
    assert "src/algorithms/part_size.py" in capsys.readouterr().out


def test_a_folder_can_be_added_to_a_processor(project: Path) -> None:
    assert main(["watch", "input/line 2", "--processor", "blob_detection"]) == 0

    folder = next(folder for folder in review(Path("src/config")).folders if folder.key == "line_2")
    assert (folder.path, folder.processor, folder.file) == (
        "input/line 2",
        "blob_detection",
        "algorithms/line_2.toml",
    )
    assert review(Path("src/config")).problems == []
    assert Path("src/config/algorithms/line_2.toml").read_text(encoding="utf-8") == Path(
        "src/config/algorithms/blob_detection.toml",
    ).read_text(encoding="utf-8")


def test_a_processor_without_a_folder_gets_its_default_settings(project: Path) -> None:
    Path("src/config/algorithms/analysis_probe.toml").unlink(missing_ok=True)

    assert main(["watch", "input/probe", "--processor", "analysis_probe"]) == 0

    folder = next(folder for folder in review(Path("src/config")).folders if folder.key == "probe")
    assert all(setting.value == setting.default for setting in folder.settings)
    assert review(Path("src/config")).problems == []


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        (["new", "Bad-Name", "--folder", "x"], "small letters"),
        (["new", "class", "--folder", "x"], "small letters"),
        (["new", "blob_detection", "--folder", "x"], "already"),
        (["new", "registry", "--folder", "x"], "already"),
        (["new", "fine", "--folder", "input/blob_detection"], "already"),
        (["watch", "input/blob_detection", "--processor", "edge_detection"], "already"),
        (["watch", "input/new", "--processor", "nope"], "no processor nope"),
        (["watch", 'input/a"b', "--processor", "blob_detection"], "quotation"),
    ],
)
def test_a_refused_command_changes_nothing(
    project: Path, capsys: pytest.CaptureFixture[str], arguments: list[str], reason: str
) -> None:
    before = everything(project)

    assert main(arguments) == 1

    assert reason in capsys.readouterr().err
    assert everything(project) == before


def test_check_says_what_is_wrong_and_fails(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check"]) == 0
    assert "blob_detection" in capsys.readouterr().out

    path = Path("src/config/algorithms/blob_detection.toml")
    path.write_text(path.read_text(encoding="utf-8").replace("min_area", "min_aera"), encoding="utf-8")

    assert main(["check"]) == 1
    assert "Did you mean detector.min_area?" in capsys.readouterr().err


def test_check_says_which_folder_is_missing(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    Path("input/blob_detection").mkdir(parents=True)

    assert main(["check"]) == 0  # it can still be created while the pipeline runs

    lines = capsys.readouterr().out.splitlines()
    assert "does not exist yet" not in next(line for line in lines if line.startswith("input/blob_detection"))
    assert "does not exist yet" in next(line for line in lines if line.startswith("input/edge_detection"))
