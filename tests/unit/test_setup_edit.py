"""Settings files are changed without losing anything else in them, and every change is logged."""

from __future__ import annotations

import contextlib
import shutil
import sqlite3
import threading
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest

from src.access.accounts import Caller, Role
from src.access.journal import Journal
from src.access.store import Store
from src.algorithms.settings import Setting
from src.setup import edit
from src.setup.edit import Change, EditRefusedError, SettingsEditor, set_value
from src.setup.review import review

BLOB = "algorithms/blob_detection.toml"
EVE = Caller("eve", Role.EDITOR)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    shutil.copytree("src/config", tmp_path / "src/config", ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    return tmp_path / "src/config"


@pytest.fixture
def journal(tmp_path: Path) -> Journal:
    return Journal(Store(tmp_path / "data/dashboard.db"))


@pytest.fixture
def editor(root: Path, journal: Journal) -> SettingsEditor:
    return SettingsEditor(root, journal)


def leaks(journal: Journal, secret: str) -> bool:
    return any(secret.encode() in path.read_bytes() for path in journal.store.path.parent.iterdir())


class TestSetValue:
    @pytest.mark.parametrize(
        ("before", "name", "value", "after"),
        [
            ("[a]\nx = 1  # why\ny = 2\n", "a.x", 5, "[a]\nx = 5  # why\ny = 2\n"),
            ("[a]\nx = 1\n[b]\nx = 1\n", "b.x", 5, "[a]\nx = 1\n[b]\nx = 5\n"),
            ('x = "a # b" # c', "x", "d # e", 'x = "d # e" # c'),
            ("[a]\nx = [\n  1,\n  2,\n] # end\ny = 1\n", "a.x", ["p"], '[a]\nx = ["p"] # end\ny = 1\n'),
            ("[a] # section\n\ny = 1\n", "a.x", 0.5, "[a] # section\nx = 0.5\n\ny = 1\n"),
            ("y = 1\n", "a.x", True, "y = 1\n\n[a]\nx = true\n"),
            ("y = 1\n\n[a]\nz = 1\n", "x", 2, "x = 2\ny = 1\n\n[a]\nz = 1\n"),
            ("[a]\nxx = 1\nx = 2", "a.x", 3, "[a]\nxx = 1\nx = 3"),
            ("[a]\r\nx = 1\r\n", "a.x", 3, "[a]\r\nx = 3\r\n"),
        ],
    )
    def test_only_the_value_changes(self, before: str, name: str, value: object, after: str) -> None:
        assert set_value(before, name, value) == after

    @pytest.mark.parametrize(
        "text", ["a = {x = 1}\n", "a.x = 1\n", '["a"]\nx = 1\n', 's = """\n[a]\nx = 1\n"""\n[a]\nx = 2\n']
    )
    def test_a_form_it_does_not_understand_is_refused_or_right(self, text: str) -> None:
        expected = tomllib.loads(text)
        expected["a"]["x"] = 5
        with contextlib.suppress(EditRefusedError):
            assert tomllib.loads(set_value(text, "a.x", 5)) == expected

    def test_a_refusal_says_what_to_do(self) -> None:
        with pytest.raises(EditRefusedError, match="by hand"):
            set_value("a = {x = 1}\n", "a.x", 5)

    def test_comments_inside_of_a_list_are_not_lost(self) -> None:
        with pytest.raises(EditRefusedError, match="by hand"):
            set_value('x = [\n  ".png", # our camera\n]\n', "x", [".jpg"])
        assert set_value('x = [".a#b",\n ".c"]\n', "x", [".d"]) == 'x = [".d"]\n'

    @pytest.mark.parametrize("value", ['"; x = 1 #', "line\nbreak", "\\", "ü€\x7f"])
    def test_a_text_stays_a_text(self, value: str) -> None:
        assert tomllib.loads(set_value("[a]\nx = 'old'\ny = 1\n", "a.x", value)) == {"a": {"x": value, "y": 1}}


def test_a_change_is_written_and_logged(editor: SettingsEditor, root: Path, journal: Journal) -> None:
    comment = "# Area filter (blob size in pixels^2)"
    editor.apply([Change(BLOB, "detector.min_area", 100, 250)], EVE, reason="Dust was counted")

    text = (root / BLOB).read_text(encoding="utf-8")
    assert comment in text
    assert tomllib.loads(text)["detector"]["min_area"] == 250
    entry = journal.entries()[0]
    assert (entry.kind, entry.action, entry.actor) == ("setting", "setting_changed", "eve")
    assert (entry.place, entry.subject, entry.before, entry.after) == (BLOB, "detector.min_area", 100, 250.0)
    assert entry.reason == "Dust was counted"


def test_a_value_the_file_leaves_out_can_be_set(editor: SettingsEditor, root: Path) -> None:
    (root / BLOB).write_text("", encoding="utf-8")

    editor.apply([Change(BLOB, "detector.min_area", 100, 5)], EVE)

    assert tomllib.loads((root / BLOB).read_text(encoding="utf-8")) == {"detector": {"min_area": 5}}


@pytest.mark.parametrize(
    ("file", "name", "after", "reason"),
    [
        (BLOB, "detector.min_area", -1, "at least 0"),
        (BLOB, "detector.min_area", "big", "must be a number"),
        (BLOB, "detector.min_area", float("nan"), "must be a number"),
        (BLOB, "detector.min_area", [1], "must be a number"),
        (BLOB, "detector.min_area", None, "must be a number"),
        (BLOB, "algorithm.min_blob_count", 10**30, "too large"),
        (BLOB, "detector.unknown", 1, "cannot be changed here"),
        ("algorithms/analysis_probe.toml", "event_count", 1, "cannot be changed here"),
        ("../../secret.toml", "x", 1, "cannot be changed here"),
        ("kafka.toml", "broker.bootstrap_servers", "evil:9092", "cannot be changed here"),
        ("minio.toml", "connection.secret_key", "x", "cannot be changed here"),
        ("pipeline.toml", "ingest.endings", ["png"], "start with a dot"),
        ("pipeline.toml", "ingest.endings", [], "at least one"),
        ("pipeline.toml", "workers.max_workers", "many", "whole number or auto"),
        ("pipeline.toml", "workers.max_workers", 0, "at least 1"),
    ],
)
def test_a_wrong_change_changes_nothing(
    editor: SettingsEditor, root: Path, journal: Journal, file: str, name: str, after: object, reason: str
) -> None:
    before = {path: path.read_bytes() for path in root.rglob("*.toml")}
    current = {(v.file, v.name): v.value for v in review(root).general} | {
        (folder.file, v.name): v.value for folder in review(root).folders for v in folder.settings
    }
    entries = len(journal.entries())

    with pytest.raises(EditRefusedError) as refused:
        editor.apply([Change(file, name, current.get((file, name)), after)], EVE)

    assert reason in refused.value.problems[f"{file} {name}"]
    assert {path: path.read_bytes() for path in root.rglob("*.toml")} == before
    assert len(journal.entries()) == entries


def test_general_settings_can_be_changed(editor: SettingsEditor, root: Path) -> None:
    editor.apply(
        [
            Change("pipeline.toml", "workers.max_workers", "auto", 3),
            Change(
                "pipeline.toml",
                "ingest.endings",
                [".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"],
                [".png"],
            ),
        ],
        EVE,
    )

    general = {value.name: value.value for value in review(root).general}
    assert (general["workers.max_workers"], general["ingest.endings"]) == (3, [".png"])
    assert review(root).problems == []


def test_a_file_with_the_former_name_of_a_setting_can_be_changed_too(editor: SettingsEditor, root: Path) -> None:
    file = root / "pipeline.toml"
    file.write_text(file.read_text().replace("\nendings = [", "\nallowed_image_exts = ["))
    known = {value.name: value.value for value in review(root).general}
    name = "ingest.allowed_image_exts"

    editor.apply([Change("pipeline.toml", name, known[name], [".csv"])], EVE)

    assert {value.name: value.value for value in review(root).general}[name] == [".csv"]
    assert 'allowed_image_exts = [".csv"]' in file.read_text().replace("\n  ", "").replace("\n]", "]")


def test_one_wrong_value_keeps_the_others_from_being_written(editor: SettingsEditor, root: Path) -> None:
    before = (root / BLOB).read_bytes()
    changes = [Change(BLOB, "detector.min_area", 100, 5), Change(BLOB, "detector.max_area", 50000, -5)]

    with pytest.raises(EditRefusedError):
        editor.apply(changes, EVE)

    assert (root / BLOB).read_bytes() == before


def test_values_that_contradict_each_other_are_refused(editor: SettingsEditor, root: Path) -> None:
    before = (root / BLOB).read_bytes()

    for name, value, after in (("detector.min_area", 100, 50001), ("detector.max_area", 50000, 99)):
        with pytest.raises(EditRefusedError) as refused:
            editor.apply([Change(BLOB, name, value, after)], EVE)
        assert "min_area must not be above detector.max_area" in refused.value.problems[f"{BLOB} {name}"]
    assert (root / BLOB).read_bytes() == before

    both = [Change(BLOB, "detector.min_area", 100, 60000), Change(BLOB, "detector.max_area", 50000, 70000)]
    editor.apply(both, EVE)
    assert review(root).problems == []


def test_a_contradiction_made_by_hand_does_not_keep_other_settings_from_being_changed(
    editor: SettingsEditor, root: Path
) -> None:
    path = root / BLOB
    path.write_text(path.read_text().replace("min_area = 100", "min_area = 60000"))

    editor.apply([Change(BLOB, "algorithm.min_blob_count", 1, 2)], EVE)
    editor.apply([Change(BLOB, "detector.min_area", 60000, 10)], EVE)

    assert review(root).problems == []


def test_someone_elses_change_is_not_overwritten(editor: SettingsEditor) -> None:
    editor.apply([Change(BLOB, "detector.min_area", 100, 250)], EVE)

    with pytest.raises(EditRefusedError) as refused:
        editor.apply([Change(BLOB, "detector.min_area", 100, 300)], Caller("bob", Role.EDITOR))

    assert refused.value.is_conflict
    assert "250" in refused.value.problems[f"{BLOB} detector.min_area"]


def test_a_change_outside_of_the_dashboard_is_logged(editor: SettingsEditor, root: Path, journal: Journal) -> None:
    editor.notice_outside_changes()
    assert [entry.action for entry in journal.entries()] == ["log_started"]
    text = (root / BLOB).read_text(encoding="utf-8")
    text = text.replace("min_area = 100", "min_area = 250").replace("max_area = 50000", "")
    (root / BLOB).write_text(text, encoding="utf-8")

    editor.notice_outside_changes()
    editor.notice_outside_changes()

    found = [
        (entry.actor, entry.place, entry.subject, entry.before, entry.after)
        for entry in journal.entries(kinds=("setting",))
    ]
    assert sorted(found, key=str) == [
        ("outside the dashboard", BLOB, "detector.max_area", 50000, None),
        ("outside the dashboard", BLOB, "detector.min_area", 100, 250),
    ]


def test_a_change_of_the_dashboard_is_logged_once(editor: SettingsEditor, journal: Journal) -> None:
    editor.apply([Change(BLOB, "detector.min_area", 100, 250)], EVE)
    editor.notice_outside_changes()

    assert [entry.actor for entry in journal.entries(kinds=("setting",))] == ["eve"]


def test_secrets_are_not_in_the_log(editor: SettingsEditor, root: Path, journal: Journal) -> None:
    editor.notice_outside_changes()
    path = root / "minio.toml"
    path.write_text(path.read_text().replace('secret_key = ""', 'secret_key = "hunter2"'), encoding="utf-8")

    editor.notice_outside_changes()

    [entry, _] = journal.entries()
    assert (entry.place, entry.subject) == ("minio.toml", "connection.secret_key")
    assert (entry.before, entry.after) == ("", "hidden")
    assert not leaks(journal, "hunter2")


def test_a_broken_file_does_not_stop_the_log(editor: SettingsEditor, root: Path, journal: Journal) -> None:
    editor.notice_outside_changes()
    whole = (root / BLOB).read_text(encoding="utf-8")
    (root / BLOB).write_text("[broken", encoding="utf-8")
    editor.notice_outside_changes()
    (root / BLOB).write_text(whole.replace("min_area = 100", "min_area = 250"), encoding="utf-8")
    editor.notice_outside_changes()

    [entry] = journal.entries(kinds=("setting",))
    assert (entry.before, entry.after) == (100, 250)


def test_a_file_that_cannot_be_written_leaves_no_trace_in_the_log(
    editor: SettingsEditor, journal: Journal, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor.notice_outside_changes()

    def refuse(*_args: object) -> None:
        raise PermissionError

    monkeypatch.setattr("src.setup.edit.os.replace", refuse)

    with pytest.raises(EditRefusedError, match="cannot be written"):
        editor.apply([Change(BLOB, "detector.min_area", 100, 250)], EVE)

    assert journal.entries(kinds=("setting",)) == []


def test_changes_at_the_same_time_are_all_kept(editor: SettingsEditor, root: Path, journal: Journal) -> None:
    editor.notice_outside_changes()
    names = {
        "detector.min_area": 100,
        "detector.max_area": 50000,
        "detector.min_threshold": 10,
        "detector.max_threshold": 200,
    }
    threads = [
        threading.Thread(target=editor.apply, args=([Change(BLOB, name, value, value + 1)], EVE))
        for name, value in names.items()
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    detector = tomllib.loads((root / BLOB).read_text(encoding="utf-8"))["detector"]
    assert {f"detector.{name}": detector[name.split(".")[-1]] for name in ("min_area", "max_area")} == {
        "detector.min_area": 101,
        "detector.max_area": 50001,
    }
    assert len(journal.entries(kinds=("setting",))) == 4


def test_permissions_of_the_file_stay(editor: SettingsEditor, root: Path) -> None:
    (root / BLOB).chmod(0o640)

    editor.apply([Change(BLOB, "detector.min_area", 100, 250)], EVE)

    assert (root / BLOB).stat().st_mode & 0o777 == 0o640
    assert [path.name for path in (root / "algorithms").iterdir() if path.suffix != ".toml"] == []


def test_two_files_are_changed_together_or_not_at_all(editor: SettingsEditor, root: Path) -> None:
    first = Change("pipeline.toml", "workers.max_workers", "auto", 3)
    with pytest.raises(EditRefusedError):
        editor.apply([first, Change("flink.toml", "windows.tumbling_size_sec", 60, -1)], EVE)
    assert {value.name: value.value for value in review(root).general}["workers.max_workers"] == "auto"

    editor.apply([first, Change("flink.toml", "windows.tumbling_size_sec", 60, 30)], EVE)
    general = {value.name: value.value for value in review(root).general}
    assert (general["workers.max_workers"], general["windows.tumbling_size_sec"]) == (3, 30)


def test_a_file_the_worker_opens_cannot_be_chosen_in_the_dashboard(editor: SettingsEditor, root: Path) -> None:
    """A model file can contain code."""
    routes = root / "routes.toml"
    text = routes.read_text(encoding="utf-8").replace(
        'algorithm = "blob_detection"', 'algorithm = "model_yolo_segmentation"'
    )
    routes.write_text(text.replace(BLOB, "algorithms/model_yolo_segmentation.toml"), encoding="utf-8")
    file = "algorithms/model_yolo_segmentation.toml"

    with pytest.raises(EditRefusedError, match="Nothing was saved"):
        editor.apply([Change(file, "model.name", "yolov8n-seg.pt", "https://example.org/x.pt")], EVE)
    editor.apply([Change(file, "model.iou_threshold", 0.45, 0.5)], EVE)


def test_secrets_of_every_shape_stay_out_of_the_log(editor: SettingsEditor, root: Path, journal: Journal) -> None:
    editor.notice_outside_changes()
    (root / "extra.toml").write_text(
        """password = "hunter2"
        [service]
        api_token = "hunter2"
        url = "http://user:hunter2@host/"
        [[target]]
        secret_key = "hunter2"
        """,
        encoding="utf-8",
    )
    editor.notice_outside_changes()

    assert not leaks(journal, "hunter2")
    shown = {entry.subject: entry.after for entry in journal.entries(kinds=("setting",))}
    assert shown == dict.fromkeys(("password", "service.api_token", "service.url", "target"), "hidden")


@pytest.mark.parametrize("path", ["./algorithms/blob_detection.toml", "algorithms/../algorithms/blob_detection.toml"])
def test_another_spelling_of_the_file_does_not_confuse_the_log(
    editor: SettingsEditor, root: Path, journal: Journal, path: str
) -> None:
    routes = root / "routes.toml"
    routes.write_text(routes.read_text(encoding="utf-8").replace(f'"{BLOB}"', f'"{path}"'), encoding="utf-8")
    editor.notice_outside_changes()

    editor.apply([Change(path, "detector.min_area", 100, 250)], EVE)
    editor.notice_outside_changes()

    assert [entry.actor for entry in journal.entries(kinds=("setting",))] == ["eve"]


def test_letters_of_every_language_are_logged_once(editor: SettingsEditor, root: Path, journal: Journal) -> None:
    rule = Setting("x", "a", "")
    with patch.object(SettingsEditor, "_editable", return_value={(BLOB, "x"): (rule, "a")}):
        editor.apply([Change(BLOB, "x", "a", "cüda")], EVE)
    editor.notice_outside_changes()

    assert [entry.actor for entry in journal.entries(kinds=("setting",))] == ["eve"]


def test_someone_who_lost_the_role_meanwhile_changes_nothing(editor: SettingsEditor, root: Path) -> None:
    def refuse(_database: object, _role: Role) -> None:
        raise PermissionError

    before = (root / BLOB).read_bytes()
    with pytest.raises(PermissionError):
        editor.apply([Change(BLOB, "detector.min_area", 100, 250)], Caller("eve", Role.EDITOR, still=refuse))
    assert (root / BLOB).read_bytes() == before


def two_spellings(root: Path) -> str:
    """Let the folders of blobs and edges use one file, written in two ways."""
    other = f"algorithms/../{BLOB}"
    routes = root / "routes.toml"
    text = routes.read_text(encoding="utf-8").replace("algorithms/edge_detection.toml", other)
    routes.write_text(text.replace('algorithm = "edge_detection"', 'algorithm = "blob_detection"'), encoding="utf-8")
    return other


def test_two_spellings_of_a_file_do_not_lose_a_change(editor: SettingsEditor, root: Path) -> None:
    other = two_spellings(root)

    editor.apply([Change(BLOB, "detector.min_area", 100, 250), Change(other, "detector.max_area", 50000, 600)], EVE)

    detector = tomllib.loads((root / BLOB).read_text(encoding="utf-8"))["detector"]
    assert (detector["min_area"], detector["max_area"]) == (250, 600)
    with pytest.raises(EditRefusedError, match="Nothing was saved"):
        editor.apply([Change(BLOB, "detector.min_area", 250, 1), Change(other, "detector.min_area", 250, 2)], EVE)


def test_a_change_that_cannot_be_logged_is_taken_back_while_others_wait(
    editor: SettingsEditor, root: Path, journal: Journal, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor.notice_outside_changes()
    before = {path: path.read_bytes() for path in root.rglob("*.toml")}
    replace = edit._replace
    locked: list[bool] = []

    def watched(path: Path, content: bytes) -> None:
        with contextlib.closing(sqlite3.connect(journal.store.path, timeout=0)) as other:
            try:
                other.execute("BEGIN IMMEDIATE")
                locked.append(False)
            except sqlite3.OperationalError:
                locked.append(True)
        replace(path, content)

    monkeypatch.setattr(edit, "_replace", watched)
    with journal.store.write() as database:
        database.execute("CREATE TABLE stop (x INTEGER REFERENCES users (id) DEFERRABLE INITIALLY DEFERRED)")

    def fail_at_the_end(database: sqlite3.Connection, _role: Role) -> None:
        database.execute("INSERT INTO stop VALUES (999)")  # noticed only by the commit

    changes = [
        Change("pipeline.toml", "workers.max_workers", "auto", 3),
        Change("flink.toml", "windows.tumbling_size_sec", 60, 30),
    ]
    with pytest.raises(sqlite3.IntegrityError):
        editor.apply(changes, Caller("eve", Role.EDITOR, still=fail_at_the_end))

    assert locked == [True] * 4  # two written, two taken back
    assert {path: path.read_bytes() for path in root.rglob("*.toml")} == before
    assert journal.entries(kinds=("setting",)) == []


def test_one_file_that_cannot_be_taken_back_does_not_stop_the_others(root: Path) -> None:
    gone, other = root / "nowhere/x.toml", root / "flink.toml"

    edit._take_back({gone: b"", other: b"old"})

    assert other.read_bytes() == b"old"


def test_an_address_with_a_password_is_not_accepted(editor: SettingsEditor, journal: Journal) -> None:
    rule = Setting("url", "http://a", "")
    with (
        patch.object(SettingsEditor, "_editable", return_value={(BLOB, "url"): (rule, "http://a")}),
        pytest.raises(EditRefusedError) as refused,
    ):
        editor.apply([Change(BLOB, "url", "http://a", "http://user:hunter2@a")], EVE)

    assert "only in the file" in refused.value.problems[f"{BLOB} url"]
    assert not leaks(journal, "hunter2")


class TestRemoving:
    TEXT = "# top\n[a]\nx = 1 # one\ny = 2\n\n# about b\n[b]\nz = 3\n\n[a.c]\nq = 1\n"

    def test_a_table_goes_and_everything_else_stays(self) -> None:
        assert edit.without_table(self.TEXT, "b") == "# top\n[a]\nx = 1 # one\ny = 2\n\n# about b\n\n[a.c]\nq = 1\n"

    def test_a_value_goes_and_everything_else_stays(self) -> None:
        assert edit.without_value(self.TEXT, "a.x") == self.TEXT.replace("x = 1 # one\n", "")

    def test_what_is_not_there_changes_nothing(self) -> None:
        assert edit.without_table(self.TEXT, "nope") == edit.without_value(self.TEXT, "a.nope") == self.TEXT

    def test_a_form_it_does_not_understand_is_refused(self) -> None:
        with pytest.raises(EditRefusedError, match="by hand"):
            edit.without_value("[a]\nx = [\n 1,\n]\n", "a.x")
