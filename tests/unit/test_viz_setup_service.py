"""What the dashboard knows about the setup, and whether the pipeline uses it already."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src.setup.review import fingerprint
from src.visualization.services.prometheus_service import PrometheusQueryResult
from src.visualization.services.setup_service import SetupService


@pytest.fixture
def root(tmp_path: Path) -> Path:
    shutil.copytree("src/config", tmp_path / "src/config", ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    return tmp_path / "src/config"


def prometheus(*fingerprints: str, answers: bool = True) -> MagicMock:
    rows = [{"metric": {"fingerprint": one}, "value": [0, "1"]} for one in fingerprints]
    result = {"status": "success", "data": {"result": rows}} if answers else {}
    return MagicMock(query=MagicMock(return_value=PrometheusQueryResult(success=answers, data=result)))


def test_the_pipeline_uses_the_files_as_they_are(root: Path) -> None:
    assert SetupService(root, prometheus(fingerprint(root))).describe()["state"] == "applied"


def test_a_change_after_the_start_is_noticed(root: Path) -> None:
    service = SetupService(root, prometheus(fingerprint(root)))
    path = root / "algorithms/blob_detection.toml"
    path.write_text(path.read_text().replace("min_area = 100", "min_area = 250"))

    answer = service.describe()

    assert answer["state"] == "changed"
    folder = next(folder for folder in answer["folders"] if folder["key"] == "blob_detection")
    assert next(s["value"] for s in folder["settings"] if s["name"] == "detector.min_area") == 250


@pytest.mark.parametrize("source", [prometheus(answers=False), prometheus()])
def test_what_the_pipeline_uses_can_be_unknown(root: Path, source: MagicMock) -> None:
    assert SetupService(root, source).describe()["state"] == "unknown"


def test_two_pipelines_must_both_use_the_files(root: Path) -> None:
    assert SetupService(root, prometheus(fingerprint(root), "other")).describe()["state"] == "changed"


def test_a_broken_file_is_shown_and_the_folders_stay_as_they_were(root: Path) -> None:
    service = SetupService(root, prometheus(fingerprint(root)))
    before = service.folders()
    (root / "routes.toml").write_text("[broken")

    answer = service.describe()

    assert answer["state"] == "invalid"
    assert [problem["file"] for problem in answer["problems"]] == ["routes.toml"]
    assert service.folders() == before


def test_a_new_folder_appears_without_a_restart(root: Path) -> None:
    service = SetupService(root, prometheus())
    service.folders()
    path = root / "pipeline.toml"
    path.write_text(path.read_text() + 'second = "input/second"\n')
    with (root / "routes.toml").open("a") as file:
        file.write('[route.second]\nalgorithm = "blob_detection"\nversion = "1.0.0"\n')
        file.write('settings = "algorithms/blob_detection.toml"\n')

    assert service.folders()[-1].key == "second"


def test_the_answer_is_json(root: Path) -> None:
    json.dumps(SetupService(root, prometheus()).describe())
