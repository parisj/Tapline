"""What is shown of files that are no pictures."""

from __future__ import annotations

import tracemalloc
from pathlib import Path

import numpy as np
import pytest

from src.visualization.services.previews import ROWS, preview
from src.visualization.viewers import build_default_registry
from tests.unit.test_data_processors import sound
from tests.unit.test_viz_originals import app_with

TABLE = b"time,value\n" + b"".join(b"%d,%d.5\n" % (i, i) for i in range(1, 21))


def test_a_table_shows_its_first_rows() -> None:
    found = preview("a.csv", TABLE)

    assert found is not None
    assert (found["kind"], found["columns"], found["first"], found["mark"]) == ("table", ["time", "value"], 1, None)
    assert found["rows"][0] == ["1", "1.5"]
    assert len(found["rows"]) == ROWS
    assert "curve" not in found


def test_the_row_a_failure_names_is_marked_and_in_sight() -> None:
    found = preview("a.csv", TABLE, 'Row 17: "n/a" is not a number')

    assert found is not None
    assert (found["first"], found["mark"]) == (15, 17)
    assert found["rows"][found["mark"] - found["first"]] == ["17", "17.5"]


def test_a_line_of_a_table_is_found_as_the_row_it_belongs_to() -> None:
    table = b'time,note\n1,a\n\n2,"b\nc"\n3,d\n4,e\n'

    found = [preview("a.csv", table, f"Line {line} is not valid UTF-8") for line in (1, 2, 5, 6)]

    assert [one and one["mark"] for one in found] == [None, 1, 2, 3]


def test_a_long_column_of_numbers_is_a_curve() -> None:
    table = "v\n" + "\n".join(str(i % 7) for i in range(5000))

    found = preview("a.csv", table.encode())

    assert found is not None
    assert len(found["curve"]) == 240
    assert found["curve"][0] == [0, 6]
    marked = preview("a.csv", table.encode(), "Row 9 is wrong")
    assert marked is not None
    assert "curve" not in marked, "the row could not be marked in it"


def test_what_is_no_text_is_shown_by_its_bytes() -> None:
    data = b"\x9f\xd0\xa4\xff\x8bok\nfine\tline\nmostly a readable line \xff\n"

    found = preview("a.log", data, "Line 1 is not valid UTF-8")

    assert found is not None
    assert found["lines"] == ["9f d0 a4 ff 8b 6f 6b", "fine  line", "mostly a readable line \\xff"]
    assert (found["first"], found["mark"]) == (1, 1)


def test_a_sound_is_a_curve() -> None:
    found = preview("a.wav", sound(np.sin(np.arange(16000))))

    assert found is not None
    assert (found["kind"], found["seconds"], len(found["curve"])) == ("sound", 2, 240)


def test_a_long_sound_is_not_read_at_once() -> None:
    data = sound(np.sin(np.arange(4_000_000)), width=1)
    tracemalloc.start()

    found = preview("a.wav", data)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()

    assert found is not None
    assert found["curve"][0] == pytest.approx([-1, 1], abs=0.02)
    assert peak < len(data)


def test_a_sound_that_ends_early_has_no_preview() -> None:
    assert preview("a.wav", sound(np.zeros(1000))[:-900]) is None


@pytest.mark.parametrize("data", [b"", b"%PDF\0\1\2", b"RIFF1234WAVEfmt "])
def test_other_files_have_no_preview(data: bytes) -> None:
    assert preview("a.bin", data) is None


@pytest.mark.parametrize("mime", ["text/csv", "text/csv; charset=utf-8"])
def test_a_table_that_a_processor_wrote_looks_the_same(mime: str) -> None:
    found = build_default_registry().view(data=TABLE, mime=mime, metadata={})

    assert (found.render_type, found.data["kind"]) == ("preview", "table")


def test_the_page_gets_the_preview_only_of_the_file_that_was_processed(tmp_path: Path) -> None:
    folder = tmp_path / "parts"
    folder.mkdir()
    (folder / "a.csv").write_bytes(TABLE)

    client = app_with(folder, folder / "a.csv", TABLE).test_client()
    answer = client.get("/api/files/t1/preview")

    assert (answer.status_code, answer.json["kind"]) == (200, "table")
    assert "private" in answer.headers["Cache-Control"]
    assert client.get("/api/files/unknown/preview").status_code == 404
    (folder / "a.csv").write_bytes(b"other")
    assert client.get("/api/files/t1/preview").status_code == 404
