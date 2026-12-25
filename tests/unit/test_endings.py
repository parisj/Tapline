"""Which files of a folder are processed."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.dispatch.endings import endings_by_folder, takes
from src.dispatch.routes import RoutesConfigError, load_route, load_routes_toml
from src.setup.review import review

USUAL = [".png", ".jpg"]


def write_routes(root: Path, extra: str = "") -> Path:
    (root / "s.toml").write_text("")
    (root / "routes.toml").write_text(
        f'[route.a]\nalgorithm = "p"\nversion = "1"\nsettings = "s.toml"\n{extra}\n', encoding="utf-8"
    )
    return root / "routes.toml"


@pytest.mark.parametrize(
    ("in_route", "declared", "expected"),
    [
        ("", (), {".png", ".jpg"}),
        ("", (".csv",), {".csv"}),
        ('files = [".LOG", ".txt"]', (".csv",), {".log", ".txt"}),
        ('files = ["*"]', (), {"*"}),
    ],
)
def test_the_route_decides_then_the_processor_then_the_list_for_all(
    tmp_path: Path, in_route: str, declared: tuple[str, ...], expected: set[str]
) -> None:
    routes = load_routes_toml(write_routes(tmp_path, in_route))
    plans: Any = {"a": SimpleNamespace(processor=SimpleNamespace(files=declared))}

    assert endings_by_folder(routes, plans, USUAL) == {"a": expected}


@pytest.mark.parametrize("wrong", ['".csv"', "[]", '["csv"]', "[1]", '[".c sv"]'])
def test_wrong_endings_are_refused_with_the_place(tmp_path: Path, wrong: str) -> None:
    with pytest.raises(RoutesConfigError, match=r"\[route.a\]: 'files' must be a list of endings"):
        load_routes_toml(write_routes(tmp_path, f"files = {wrong}"))


@pytest.mark.parametrize(
    ("name", "endings", "is_taken"),
    [
        ("a.CSV", {".csv"}, True),
        ("a.csv", {".png"}, False),
        ("a", {".csv"}, False),
        ("a", {"*"}, True),
        ("a.anything", {"*"}, True),
        (".hidden", {"*"}, False),
        ("a.csv.tapline-part", {"*"}, False),
    ],
)
def test_any_file_never_means_one_that_is_hidden_or_still_copied(
    name: str, endings: set[str], *, is_taken: bool
) -> None:
    assert takes(name, endings) is is_taken


def test_the_shipped_processors_say_what_they_read() -> None:
    from src.algorithms.registry import build_default_registry

    known = build_default_registry()
    declared = {name: known.create(name, "1.0.0").files for name in ("table_check", "log_scan", "sound_level")}

    assert declared == {"table_check": (".csv", ".tsv"), "log_scan": (".log", ".txt"), "sound_level": (".wav",)}


def test_the_review_shows_what_each_folder_takes() -> None:
    folders = {folder.key: folder.endings for folder in review(Path("src/config")).folders}

    assert ".png" in folders["blob_detection"]


def test_a_route_without_files_reads_as_before(tmp_path: Path) -> None:
    write_routes(tmp_path)

    assert load_route("a", {"algorithm": "p", "version": "1", "settings": "s.toml"}, tmp_path).files == ()
