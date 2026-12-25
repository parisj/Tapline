"""What a file looks like when it is no picture: the first rows of a table, the lines of a text, the course of a sound.

The browser draws it. Here is only read what is needed for that, so that a large file does not travel to the reader.
When the reason of a failure names a row or a line, the preview begins shortly before it.
"""

from __future__ import annotations

import csv
import io
import re
from itertools import islice
from typing import Any

import numpy as np

from src.algorithms.data.sound_level import read_wave
from src.algorithms.data.text import FileError, number_in

ROWS = 12
_COLUMNS = 6
_LONGEST_CELL = 40
_LONGEST_LINE = 160
_POINTS = 240
_FEWEST_POINTS = 48  # with fewer rows the table itself says more than a curve
_SIGNAL_COLUMNS = 2
_READ = 4 * 1024**2
_BEFORE = 2
_TABLES = (".csv", ".tsv")
_PLACE = re.compile(r"\b(row|line) (\d{1,9})\b", re.IGNORECASE)


def preview(name: str, data: bytes, error: str | None = None) -> dict[str, Any] | None:
    """Return what can be drawn of a file, or None when nothing is known about its kind."""
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return _sound(data)
    if not data or b"\0" in data[:4096]:
        return None
    text = data[:_READ].decode("utf-8", "replace")
    lines = text.lstrip("\ufeff").splitlines()
    mark = _place(error)
    if name.lower().endswith(_TABLES):
        return _table(lines, mark)
    first = _first(mark, len(lines))
    return {
        "kind": "text",
        "first": first,
        "mark": mark,
        "lines": [_shown(line, _LONGEST_LINE) for line in lines[first - 1 : first - 1 + ROWS]],
    }


def _place(error: str | None) -> int | None:
    """Return which row or line a reason names: 3 for "Row 3: ..."."""
    found = _PLACE.search(error or "")
    return int(found.group(2)) if found else None


def _first(mark: int | None, count: int) -> int:
    if mark is None or mark > count:
        return 1
    return max(1, mark - _BEFORE)


def _shown(text: str, longest: int) -> str:
    """Leave out what a browser cannot show, and cut what is long."""
    return "".join(sign if sign.isprintable() else "\ufffd" for sign in text.replace("\t", "  ")[:longest])


def _table(lines: list[str], mark: int | None) -> dict[str, Any] | None:
    separator = max(",;\t", key=lines[0].count) if lines else ","
    try:
        rows = [row for row in csv.reader(io.StringIO("\n".join(lines)), delimiter=separator) if row]
    except csv.Error:
        return None
    if len(rows) < 2:
        return None
    names, *cells = rows
    first = _first(mark, len(cells))
    # Values over time are a curve. Whatever has more columns is read as a table.
    curve = _curve([row[-1] for row in cells]) if mark is None and len(names) <= _SIGNAL_COLUMNS else None
    return {
        "kind": "table",
        "columns": [_shown(name, _LONGEST_CELL) for name in names[:_COLUMNS]],
        "first": first,
        "mark": mark,
        "rows": [
            [_shown(cell.strip(), _LONGEST_CELL) for cell in row[:_COLUMNS]]
            for row in islice(cells, first - 1, first - 1 + ROWS)
        ],
        **({"curve": curve} if curve else {}),
    }


def _curve(cells: list[str]) -> list[list[float]] | None:
    """Return the lowest and highest value of every piece of a long column of numbers."""
    values = [number_in(cell) for cell in cells]
    if len(values) < _FEWEST_POINTS or None in values or not np.isfinite(np.array(values, float)).all():
        return None
    return _pieces(np.array(values, float))


def _sound(data: bytes) -> dict[str, Any] | None:
    try:
        samples, rate = read_wave(data)
    except FileError:
        return None
    if not len(samples):
        return None
    return {"kind": "sound", "seconds": round(len(samples) / rate, 3), "curve": _pieces(samples)}


def _pieces(values: np.ndarray[Any, np.dtype[np.float64]]) -> list[list[float]]:
    parts = np.array_split(values, min(_POINTS, len(values)))
    return [[round(float(part.min()), 6), round(float(part.max()), 6)] for part in parts]
