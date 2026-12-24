"""Trying, adding and changing processors, in a copy of the project."""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
import threading
import tomllib
from pathlib import Path

import cv2
import numpy as np
import pytest

from src.access.accounts import Caller, Role
from src.access.journal import Journal
from src.access.store import Store
from src.algorithms import registry
from src.setup.code import ProcessorCode
from src.setup.edit import SettingsEditor
from src.setup.extend import Module, RefusedError, example
from src.setup.trial import Trials

DEV = Caller("eve", Role.DEVELOPER, via="Claude")


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    shutil.copytree("src", tmp_path / "src", ignore=shutil.ignore_patterns("__pycache__", "static"))
    monkeypatch.setattr(registry, "forget_loaded", lambda _module: None)  # The tests keep their own registry.
    folder = tmp_path / "input/blob_detection"
    folder.mkdir(parents=True)
    for i in range(4):
        image = np.full((200, 300, 3), 230, np.uint8)
        for k in range(i + 1):
            cv2.circle(image, (40 + 60 * k, 100), 8 + 6 * k, (60, 60, 60), -1)
        cv2.imwrite(str(folder / f"part{i}.png"), image)
        os.utime(folder / f"part{i}.png", (1_800_000_000 + i, 1_800_000_000 + i))
    return tmp_path


@pytest.fixture
def journal(tmp_path: Path) -> Journal:
    return Journal(Store(tmp_path / "data/dashboard.db"))


@pytest.fixture
def trials(project: Path) -> Trials:
    return Trials(project)


@pytest.fixture
def code(project: Path, journal: Journal, trials: Trials) -> ProcessorCode:
    return ProcessorCode(project, SettingsEditor(project / "src/config", journal), trials, is_enabled=True)


def everything(project: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in (project / "src").rglob("*") if path.is_file()}


def checked(project: Path) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "src.setup", "check"]
    return subprocess.run(command, cwd=project, capture_output=True, text=True, check=False)


class TestTrial:
    def test_other_settings_are_compared_with_those_in_the_file(self, trials: Trials) -> None:
        result = trials.evaluate("blob_detection", changes={"detector.min_area": 800.0}, count=3)

        assert result["files"] == ["part3.png", "part2.png", "part1.png"]  # the newest
        now, changed = (result[part]["metrics"]["blob_count"] for part in ("now", "changed"))
        assert (now["count"], now["mean"]) == (3, 3.0)
        assert changed["mean"] < now["mean"]
        assert result["now"]["ms_per_file"] > 0

    def test_pictures_are_returned_small(self, trials: Trials) -> None:
        code = (
            example("blob_detection")
            .text.replace("import Measurement,", "import Artifact, Measurement,")
            .replace(
                "            },\n        )",
                '            },\n            artifacts=(Artifact("a.png", "image/png", image_bytes * 1),),\n        )',
            )
        )

        changed = trials.evaluate("blob_detection", code=code, count=3, images=2)["changed"]

        assert changed["artifacts"] == ["a.png"]
        assert [image["file"] for image in changed["images"]] == ["part3.png", "part2.png"]
        picture = cv2.imdecode(np.frombuffer(base64.b64decode(changed["images"][0]["png"]), np.uint8), cv2.IMREAD_COLOR)
        assert picture.shape == (200, 300, 3)

    @pytest.mark.parametrize(
        ("changes", "reason"),
        [
            ({"detector.min_area": -1}, "at least 0"),
            ({"detector.nope": 1}, "no setting that can be changed"),
            ({"detector.min_area": 50001}, "min_area must not be above detector.max_area"),
        ],
    )
    def test_a_wrong_setting_is_refused(self, trials: Trials, changes: dict, reason: str) -> None:
        with pytest.raises(RefusedError, match=reason):
            trials.evaluate("blob_detection", changes=changes)

    def test_a_folder_without_files_is_named(self, trials: Trials) -> None:
        with pytest.raises(RefusedError, match="does not exist"):
            trials.evaluate("edge_detection")

    def test_files_outside_of_the_folder_are_not_read(self, trials: Trials, project: Path) -> None:
        (project / "secret.png").write_bytes(b"x")
        link = project / "input/blob_detection/link.png"
        link.symlink_to(project / "secret.png")

        assert "link.png" not in trials.evaluate("blob_detection", count=20)["files"]

    def test_a_file_that_fails_is_reported_with_the_line(self, trials: Trials) -> None:
        code = example("blob_detection").text.replace(
            "        limit = ", "        raise KeyError('x')\n        limit = "
        )

        failed = trials.evaluate("blob_detection", code=code, count=2)["changed"]["failed"]

        assert [failure["file"] for failure in failed] == ["part3.png", "part2.png"]
        assert "KeyError" in failed[0]["error"]
        assert "blob_detection.py, line" in failed[0]["error"]

    def test_code_cannot_write_files_or_see_passwords(
        self, trials: Trials, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MINIO_SECRET_KEY", "hunter2")
        target = project / "written.txt"
        code = example("blob_detection").text.replace(
            "        limit = ",
            f"        import os\n        assert 'MINIO_SECRET_KEY' not in os.environ\n"
            f"        with open({str(target)!r}, 'w') as file: file.write('x' * 10)\n        limit = ",
        )

        failed = trials.evaluate("blob_detection", code=code, count=1)["changed"]["failed"]

        assert failed[0]["error"].startswith("OSError")  # and not the AssertionError about the password
        assert target.read_text() == ""

    def test_code_that_does_not_end_is_stopped(self, trials: Trials, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("src.setup.trial._SECONDS", 3)

        with pytest.raises(RefusedError, match="longer than 3 seconds"):
            trials.check("x", "while True: pass")

    @pytest.mark.parametrize(
        ("code", "reason"),
        [
            ("import nothing_like_this", "ModuleNotFoundError"),
            ("x = (", "SyntaxError"),
            ("x = 1", "exactly one class"),
            ("import sys; sys.exit(0)", "SystemExit"),
            ("import os; os._exit(0)", "without an answer"),
            (example("other").text, "exactly one class"),
            (example("part_size").text.replace('"Measures the size of a file."', '""'), "needs a description"),
            (example("part_size").text.replace("500.0, ", "-5.0, "), "default of a setting is wrong"),
        ],
    )
    def test_code_that_does_not_work_is_explained(self, trials: Trials, code: str, reason: str) -> None:
        with pytest.raises(RefusedError, match=reason):
            trials.check("part_size", code)

    def test_an_answer_without_end_is_stopped(self, trials: Trials) -> None:
        code = example("blob_detection").text.replace("Measurement(size_kb,", "Measurement('x' * 20_000_000,")
        with pytest.raises(RefusedError, match="too much"):
            trials.evaluate("blob_detection", code=code, count=1)

    def test_broken_settings_are_named(self, trials: Trials, project: Path) -> None:
        (project / "src/config/routes.toml").write_text("[broken")
        with pytest.raises(RefusedError, match="cannot be read"):
            trials.evaluate("blob_detection")

    def test_what_code_prints_does_not_disturb(self, trials: Trials) -> None:
        assert trials.check("part_size", example("part_size").text + "\nprint('hello')\n").version == "1.0.0"


class TestCreate:
    def test_a_processor_is_complete_and_logged_with_its_code(
        self, code: ProcessorCode, project: Path, journal: Journal
    ) -> None:
        text = example("part_size").text.replace("500.0", "300.0")

        code.create("part_size", "input/parts", text, DEV, "Parts are weighed by their file")

        assert (project / "src/algorithms/part_size.py").read_text() == text
        assert (project / "input/parts").is_dir()
        assert tomllib.loads((project / "src/config/algorithms/part_size.toml").read_text()) == {
            "large_above_kb": 300.0
        }
        done = checked(project)
        assert done.returncode == 0, done.stderr
        assert "input/parts  ->  part_size 1.0.0" in done.stdout
        entries = journal.entries(kinds=("setting",))
        written_ones = [entry for entry in entries if entry.action != "code_tried"]
        assert {(e.actor, e.via, e.reason) for e in written_ones} == {
            ("eve", "Claude", "Parts are weighed by their file"),
        }
        written = next(entry for entry in entries if entry.place == "src/algorithms/part_size.py")
        assert (written.action, written.before) == ("code_changed", None)
        assert "+class PartSize(Processor):" in written.detail
        assert {entry.place for entry in entries} >= {"routes.toml", "pipeline.toml", "src/algorithms/registry.py"}

    @pytest.mark.parametrize(
        ("name", "folder"),
        [
            ("blob_detection", "input/x"),
            ("Bad", "input/x"),
            ("../x", "input/x"),
            ("fine", "/etc"),
            ("fine", "../x"),
            ("fine", "src/x"),
            ("fine", "."),
            ("fine", ".git/x"),
            ("fine", "elsewhere/x"),
            ("fine", "input/blob_detection"),
        ],
    )
    def test_a_refused_one_changes_nothing(
        self, code: ProcessorCode, project: Path, journal: Journal, name: str, folder: str
    ) -> None:
        before = everything(project)
        with pytest.raises(RefusedError):
            code.create(name, folder, None, DEV, "because")
        assert everything(project) == before
        assert journal.entries(kinds=("setting",)) == []

    @pytest.mark.parametrize(
        ("old", "new", "reason"),
        [
            ('"1.0.0"', "'1.0 \"beta\"'", "cannot be a version"),
            ('"1.0.0"', '""', "cannot be a version"),
            ('"large_above_kb", 5', '"a b", 5', "cannot name a setting"),
            ('"large_above_kb", 5', '"a\\nb = 1\\nc", 5', "cannot name a setting"),
            ('"Files above this size count as large"', '"two\\nlines"', "one line"),
            ("settings = (", 'settings = (Setting("large_above_kb", 1, "Twice"), ', "is there twice"),
            ("settings = (", 'settings = (Setting("large_above_kb.x", 1, "Both"), ', "is a section too"),
            ('"Files above this size count as large", low=0', '"x", at_most="other"', "has to name another setting"),
            (
                "settings = (",
                'settings = (Setting("low", 9, "x", at_most="high"), Setting("high", 5, "x"), ',
                "9 is above 5",
            ),
            ("500.0", "None", "must be a number"),
            ("500.0", "{}", "must be a number"),
        ],
    )
    def test_values_that_would_break_a_file_are_refused(
        self, code: ProcessorCode, project: Path, old: str, new: str, reason: str
    ) -> None:
        before = everything(project)
        with pytest.raises(RefusedError, match=reason):
            code.create("part_size", "input/parts", example("part_size").text.replace(old, new), DEV, "because")
        assert everything(project) == before

    def test_settings_in_any_order_and_any_language_are_written_right(self, code: ProcessorCode, project: Path) -> None:
        text = example("part_size").text.replace(
            "settings = (",
            'settings = (Setting("a.x", "\N{GRINNING FACE} ü", "One"), Setting("b.y", 1, "Two"),'
            ' Setting("a.z", 2, "Three"), ',
        )
        code.create("part_size", "input/parts", text, DEV, "because")
        written = tomllib.loads((project / "src/config/algorithms/part_size.toml").read_text(encoding="utf-8"))
        assert written == {"large_above_kb": 500.0, "a": {"x": "\N{GRINNING FACE} ü", "z": 2}, "b": {"y": 1}}
        assert checked(project).returncode == 0

    def test_code_that_runs_is_logged_even_when_it_is_refused(
        self, code: ProcessorCode, project: Path, journal: Journal
    ) -> None:
        with pytest.raises(RefusedError):
            code.create("part_size", "input/parts", "import os\nraise ValueError", DEV, "because")

        entry = journal.entries()[0]
        assert (entry.action, entry.actor, entry.via, entry.subject) == ("code_tried", "eve", "Claude", "part_size")
        assert "+raise ValueError" in entry.detail

    def test_a_link_does_not_lead_out_of_the_project(self, code: ProcessorCode, project: Path) -> None:
        (project / "input/out").symlink_to("/tmp")
        with pytest.raises(RefusedError, match="below input"):
            code.create("fine", "input/out/x", None, DEV, "because")

    def test_it_has_to_be_switched_on(self, project: Path, journal: Journal, trials: Trials) -> None:
        off = ProcessorCode(project, SettingsEditor(project / "src/config", journal), trials, is_enabled=False)
        for act in (
            lambda: off.create("fine", "input/x", None, DEV, "because"),
            lambda: off.change("blob_detection", "x", off.read("blob_detection").fingerprint, DEV, "because"),
        ):
            with pytest.raises(RefusedError, match="DASHBOARD_ALLOW_CODE"):
                act()

    def test_an_editor_cannot_write_code(self, code: ProcessorCode, project: Path) -> None:
        before = everything(project)
        with pytest.raises(ValueError, match="may not"):
            code.create("fine", "input/x", None, Caller("ed", Role.EDITOR), "because")
        assert everything(project) == before


class TestChange:
    def test_a_new_version_takes_registry_routes_and_settings_along(
        self, code: ProcessorCode, project: Path, journal: Journal
    ) -> None:
        file = project / "src/config/algorithms/blob_detection.toml"
        file.write_text(file.read_text().replace("min_area = 100", "min_area = 250"))
        source = code.read("blob_detection")
        text = (
            source.code.replace('return "1.1.0"', 'return "1.2.0"')
            .replace('"detector.max_area"', '"detector.largest"')
            .replace('options["detector.max_area"]', 'options["detector.largest"]')
        )

        done = code.change("blob_detection", text, source.fingerprint, DEV, "A clearer name for the largest blob")

        assert done["version"] == "1.2.0"
        assert '("blob_detection", "1.2.0")' in (project / "src/algorithms/registry.py").read_text()
        assert (
            tomllib.loads((project / "src/config/routes.toml").read_text())["route"]["blob_detection"]["version"]
            == "1.2.0"
        )
        detector = tomllib.loads(file.read_text())["detector"]
        assert (detector["min_area"], detector["largest"]) == (250, 50000)
        assert "max_area" not in detector
        result = checked(project)
        assert result.returncode == 0, result.stderr
        changed = next(e for e in journal.entries() if e.place == "src/algorithms/cv/blob_detection.py")
        assert '-        return "1.1.0"' in changed.detail
        assert changed.before != changed.after

    def test_old_values_that_contradict_new_code_give_way_to_the_defaults(
        self, code: ProcessorCode, project: Path
    ) -> None:
        source = code.read("blob_detection")
        text = source.code.replace('"Smallest blob, in square pixels", low=0', '"Smallest blob", low=0, high=90')
        text = text.replace(
            '"detector.min_circularity", 0.1, "How round a blob must be. 1 is a circle", low=0, high=1',
            '"detector.min_circularity", 0.1, "How round", low=0, high=1, at_most="detector.min_inertia_ratio"',
        )
        file = project / "src/config/algorithms/blob_detection.toml"
        file.write_text(file.read_text().replace("min_circularity = 0.1", "min_circularity = 0.8"))

        code.change("blob_detection", text.replace("100.0", "80.0"), source.fingerprint, DEV, "because")

        detector = tomllib.loads(file.read_text())["detector"]
        assert (detector["min_circularity"], detector["min_inertia_ratio"], detector["min_area"]) == (0.1, 0.1, 80)
        assert checked(project).returncode == 0

    def test_settings_that_still_fit_keep_their_comments(self, code: ProcessorCode, project: Path) -> None:
        file = project / "src/config/algorithms/blob_detection.toml"
        before = file.read_text()
        source = code.read("blob_detection")

        code.change("blob_detection", source.code + "\n# a remark\n", source.fingerprint, DEV, "because")

        assert file.read_text() == before

    def test_a_change_made_meanwhile_is_not_overwritten(self, code: ProcessorCode) -> None:
        with pytest.raises(RefusedError, match="changed meanwhile"):
            code.change("blob_detection", "x", "old", DEV, "because")

    def test_two_changes_from_the_same_code_do_not_both_win(
        self, code: ProcessorCode, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = code.read("blob_detection")
        results: list[str] = []
        both = threading.Barrier(2)
        check = code._trials.check

        def together(name: str, text: str) -> Module:
            both.wait()  # Both have seen the same code before one of them writes.
            return check(name, source.code) if text else check(name, text)

        monkeypatch.setattr(code._trials, "_free", threading.BoundedSemaphore(2))
        monkeypatch.setattr(code._trials, "check", together)

        def change(i: int) -> None:
            try:
                code.change("blob_detection", f"{source.code}\n# {i}\n", source.fingerprint, DEV, "because")
                results.append("saved")
            except RefusedError as error:
                results.append("refused" if "changed meanwhile" in str(error) else str(error))

        threads = [threading.Thread(target=change, args=(i,)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert sorted(results) == ["refused", "saved"]

    def test_code_that_does_not_load_is_not_saved(self, code: ProcessorCode, project: Path) -> None:
        before = everything(project)
        with pytest.raises(RefusedError, match="SyntaxError"):
            code.change("blob_detection", "x = (", code.read("blob_detection").fingerprint, DEV, "because")
        assert everything(project) == before

    def test_code_changed_by_hand_is_logged(self, project: Path, journal: Journal) -> None:
        editor = SettingsEditor(project / "src/config", journal)
        editor.notice_outside_changes()
        path = project / "src/algorithms/cv/edge_detection.py"
        path.write_text(path.read_text() + "# x\n")

        editor.notice_outside_changes()

        [entry] = journal.entries(kinds=("setting",))
        assert (entry.action, entry.actor, entry.place) == (
            "code_changed",
            "outside the dashboard",
            "src/algorithms/cv/edge_detection.py",
        )


SEVERAL_CHANGES = """
import sys
from pathlib import Path
from src.access.accounts import Caller, Role
from src.access.journal import Journal
from src.access.store import Store
from src.setup.code import ProcessorCode
from src.setup.edit import SettingsEditor
from src.setup.extend import example
from src.setup.review import review
from src.setup.trial import Trials

project, eve = Path(), Caller("eve", Role.DEVELOPER)
editor = SettingsEditor(project / "src/config", Journal(Store(project / "data/x.db")))
code = ProcessorCode(project, editor, Trials(project), is_enabled=True)
code.create("part_size", "input/parts", None, eve, "because")
for old, new in (("1.0.0", "1.1.0"), ("1.1.0", "1.2.0")):
    assert review(project / "src/config").problems == []
    source = code.read("part_size")
    code.change("part_size", source.code.replace(old, new), source.fingerprint, eve, "because")
found = review(project / "src/config")
assert found.problems == [], found.problems
print(next(p.version for p in found.processors if p.name == "part_size"))
"""


def test_the_dashboard_knows_the_new_code_at_once(project: Path) -> None:
    """Python takes a compiled file for current when size and second are the same."""
    done = subprocess.run(
        [sys.executable, "-c", SEVERAL_CHANGES], cwd=project, capture_output=True, text=True, check=False
    )

    assert done.stdout.strip() == "1.2.0", done.stderr
