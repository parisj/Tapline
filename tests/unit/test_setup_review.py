"""The setup is read as a whole, and everything wrong with it is said at once."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from src.algorithms.registry import build_default_registry
from src.setup.review import SetupError, fingerprint, require_valid, review

CONFIG = Path("src/config")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A copy of the shipped configuration."""
    shutil.copytree(CONFIG, tmp_path / "config", ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    return tmp_path / "config"


def change(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def use_instead_of_edges(root: Path, processor: str) -> None:
    old = 'algorithm = "edge_detection"\nversion = "2.0.0"'
    change(root / "routes.toml", old, f'algorithm = "{processor}"\nversion = "1.0.0"')


def said(root: Path) -> list[tuple[str, str]]:
    return [(problem.file, problem.message) for problem in review(root).problems]


def test_the_shipped_setup_is_valid() -> None:
    found = review(CONFIG)

    assert found.problems == []
    assert [folder.key for folder in found.folders] == [folder.processor for folder in found.folders]
    assert len(found.folders) == 5


def test_a_folder_shows_every_setting_with_its_default(root: Path) -> None:
    change(root / "algorithms/blob_detection.toml", "min_area = 100", "min_area = 250")
    change(root / "algorithms/blob_detection.toml", "max_area = 50000\n", "")

    folder = next(folder for folder in review(root).folders if folder.key == "blob_detection")

    assert (folder.processor, folder.version, folder.file) == (
        "blob_detection",
        "1.1.0",
        "algorithms/blob_detection.toml",
    )
    values = {value.name: value for value in folder.settings}
    assert (values["detector.min_area"].value, values["detector.min_area"].default) == (250, 100)
    assert values["detector.min_area"].meaning
    assert values["detector.max_area"].value == values["detector.max_area"].default == 50000


def test_everything_wrong_is_said_at_once(root: Path) -> None:
    change(root / "algorithms/blob_detection.toml", "min_area", "min_aera")
    change(root / "routes.toml", 'algorithm = "edge_detection"', 'algorithm = "egde_detection"')
    (root / "algorithms/image_quality.toml").unlink()
    (root / "algorithms/contour_analysis.toml").write_text("a = = 1", encoding="utf-8")

    problems = said(root)

    assert problems[0] == (
        "algorithms/blob_detection.toml",
        "detector.min_aera is not a setting. Did you mean detector.min_area?",
    )
    assert ("routes.toml", "[route.edge_detection]: there is no processor egde_detection 2.0.0") in problems
    assert ("algorithms/image_quality.toml", "The file does not exist") in problems
    assert any(file == "algorithms/contour_analysis.toml" and "line 1" in text for file, text in problems)
    assert len(problems) == 4


def test_a_version_that_is_gone_says_which_one_there_is(root: Path) -> None:
    change(root / "routes.toml", 'version = "2.0.0"', 'version = "1.0.0"')

    assert said(root) == [
        ("routes.toml", "[route.edge_detection]: there is no processor edge_detection 1.0.0. Its version is 2.0.0"),
    ]


def test_settings_that_contradict_each_other_stop_the_start(root: Path) -> None:
    change(root / "algorithms/image_quality.toml", "min_brightness = 30.0", "min_brightness = 230.0")
    change(root / "algorithms/blob_detection.toml", "max_area = 50000\n", "")  # so the default of 50000 counts
    change(root / "algorithms/blob_detection.toml", "min_area = 100", "min_area = 60000")

    assert said(root) == [
        (
            "algorithms/blob_detection.toml",
            "detector.min_area must not be above detector.max_area, but 60000 is above 50000",
        ),
        (
            "algorithms/image_quality.toml",
            "thresholds.min_brightness must not be above thresholds.max_brightness, but 230 is above 225",
        ),
    ]
    with pytest.raises(SetupError, match="min_brightness must not be above"):
        require_valid(root)


def test_a_folder_without_a_processor_is_a_problem(root: Path) -> None:
    change(root / "pipeline.toml", "[directories]\n", '[directories]\nextra = "./input/extra"\n')

    assert said(root) == [
        ("routes.toml", "The folder extra has no processor: [route.extra] is missing"),
    ]


def test_a_route_without_a_folder_is_only_noted(root: Path) -> None:
    with (root / "routes.toml").open("a", encoding="utf-8") as file:
        file.write('[route.spare]\nalgorithm = "blob_detection"\nversion = "1.1.0"\n')
        file.write('settings = "algorithms/blob_detection.toml"\n')

    found = review(root)

    assert found.problems == []
    assert any("spare" in note.message for note in found.notes)


@pytest.mark.parametrize("name", ["pipeline.toml", "routes.toml"])
def test_a_broken_main_file_is_a_problem_and_not_a_crash(root: Path, name: str) -> None:
    (root / name).write_text("[broken", encoding="utf-8")

    assert [file for file, _ in said(root)] == [name]


def test_a_processor_that_cannot_be_loaded_is_named(root: Path) -> None:
    registry = build_default_registry()

    def broken() -> None:
        msg = "No module named 'torch'"
        raise ModuleNotFoundError(msg)

    registry.register("needs_torch", "1.0.0", broken)
    use_instead_of_edges(root, "needs_torch")

    [problem] = review(root, registry).problems

    assert problem.message == "[route.edge_detection]: needs_torch 1.0.0 cannot be loaded: No module named 'torch'"


def test_included_processors_without_a_folder_are_listed(root: Path) -> None:
    unused = {processor.name for processor in review(root).processors if not processor.folders}

    assert unused == {
        "analysis_probe",
        "log_scan",
        "model_inference",
        "model_yolo_segmentation",
        "sound_level",
        "table_check",
        "vibration",
    }
    probe = review(root).processors[0]
    assert [(one.name, one.value) for one in probe.settings] == [
        ("pass_threshold", 0.5),
        ("event_count", 1),
    ]


def test_settings_of_a_processor_that_declares_none_are_shown_as_they_are(root: Path) -> None:
    from src.algorithms.base import Processor

    class Silent(Processor):
        name = "silent"
        version = "1.0.0"

        def run(self, data, settings):
            raise NotImplementedError

    registry = build_default_registry()
    registry.register("silent", "1.0.0", Silent)
    use_instead_of_edges(root, "silent")

    found = review(root, registry)

    assert found.problems == []
    folder = next(folder for folder in found.folders if folder.processor == "silent")
    assert ("detector.method", "canny", None) in [(s.name, s.value, s.default) for s in folder.settings]


def test_general_settings_say_where_they_come_from(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
    monkeypatch.delenv("MINIO_ENDPOINT", raising=False)

    general = {(setting.file, setting.name): setting for setting in review(root).general}

    kafka = general["kafka.toml", "broker.bootstrap_servers"]
    assert (kafka.value, kafka.variable, kafka.from_environment) == ("kafka:9092", "KAFKA_BOOTSTRAP_SERVERS", True)
    minio = general["minio.toml", "connection.endpoint"]
    assert (minio.value, minio.from_environment) == ("localhost:9000", False)


def test_no_secret_is_part_of_the_review(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINIO_SECRET_KEY", "hunter2-env")
    change(root / "minio.toml", 'secret_key = ""', 'secret_key = "hunter2-file"')
    change(root / "kafka.toml", 'protocol = "PLAINTEXT"', 'protocol = "PLAINTEXT"\nsasl_password = "hunter2-sasl"')

    assert "hunter2" not in repr(review(root))


def test_a_secret_of_a_processor_is_not_shown(root: Path) -> None:
    from src.algorithms.base import Processor

    class Silent(Processor):
        name = "silent"
        version = "1.0.0"

        def run(self, data, settings):
            raise NotImplementedError

    registry = build_default_registry()
    registry.register("silent", "1.0.0", Silent)
    use_instead_of_edges(root, "silent")
    (root / "algorithms/edge_detection.toml").write_text('api_token = "hunter2"\nname = "x"\nlimit = 5\n')

    found = review(root, registry)

    assert "hunter2" not in repr(found)
    settings = next(folder for folder in found.folders if folder.processor == "silent").settings
    assert {setting.name: bool(setting.rule) for setting in settings} == {
        "api_token": False,
        "name": False,  # nobody said what this text is for; it could name a file to open
        "limit": True,
    }


class TestFingerprint:
    def test_changes_with_a_value(self, root: Path) -> None:
        before = fingerprint(root)
        change(root / "algorithms/blob_detection.toml", "min_area = 100", "min_area = 250")
        assert fingerprint(root) != before

    def test_does_not_change_with_a_file_nobody_uses(self, root: Path) -> None:
        before = fingerprint(root)
        change(root / "algorithms/analysis_probe.toml", "event_count = 1", "event_count = 2")
        assert fingerprint(root) == before

    def test_does_not_change_with_a_comment(self, root: Path) -> None:
        before = fingerprint(root)
        change(root / "algorithms/blob_detection.toml", "min_area", "# a remark\nmin_area")
        assert fingerprint(root) == before

    def test_does_not_depend_on_secrets_or_on_the_dashboard(self, root: Path) -> None:
        before = fingerprint(root)
        change(root / "minio.toml", 'secret_key = ""', 'secret_key = "hunter2"')
        change(root / "dashboard.toml", 'kafka = ""', 'kafka = "http://localhost:1"')
        assert fingerprint(root) == before


def test_the_pipeline_does_not_start_with_a_wrong_setup(root: Path) -> None:
    require_valid(root)
    change(root / "algorithms/blob_detection.toml", "min_area", "min_aera")

    with pytest.raises(SetupError, match=r"algorithms/blob_detection.toml: detector.min_aera is not a setting"):
        require_valid(root)
