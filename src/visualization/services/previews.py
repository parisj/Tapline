"""What a file looks like when it is no picture: the first rows of a table, the lines of a text, the course of a sound.

The browser draws it. Here is only read what is needed for that, so that a large file does not travel to the reader.
When the reason of a failure names a row or a line, the preview begins shortly before it.
"""

from __future__ import annotations

import csv
import io
import re
import wave
from bisect import bisect_left
from itertools import islice, pairwise
from typing import Any

import numpy as np

from src.algorithms.data.sound_level import numbers_in
from src.algorithms.data.text import number_in, separator_of

ROWS = 12
_COLUMNS = 6
_LONGEST_CELL = 40
_LONGEST_LINE = 160
_POINTS = 240
_FEWEST_POINTS = 48  # with fewer rows the table itself says more than a curve
_SIGNAL_COLUMNS = 2
_READ = 4 * 1024**2
_MOST_UNREADABLE = 0.1  # of a line that is still shown as text
_AT_ONCE = 65_536  # samples
_BEFORE = 2
_TABLES = (".csv", ".tsv")
_PLACE = re.compile(r"\b(row|line) (\d{1,9})\b", re.IGNORECASE)


def preview(name: str, data: bytes, error: str | None = None) -> dict[str, Any] | None:
    """Return what can be drawn of a file, or None when nothing is known about its kind."""
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return _sound(data)
    if not data or b"\0" in data[:4096]:
        return None
    lines = _lines(data[:_READ].removeprefix(b"\xef\xbb\xbf"))
    kind, mark = _place(error)
    if name.lower().endswith(_TABLES):
        return _table(lines, mark, is_line=kind == "line")
    first = _first(mark, len(lines))
    return {
        "kind": "text",
        "first": first,
        "mark": mark,
        "lines": [_shown(line, _LONGEST_LINE) for line in lines[first - 1 : first - 1 + ROWS]],
    }


def _lines(data: bytes) -> list[str]:
    """Split a text into lines. What is no text is shown by its bytes: 9f d0 a4."""
    try:
        return data.decode().splitlines()
    except UnicodeDecodeError:
        return [_readable(line) for line in data.splitlines()]


def _readable(line: bytes) -> str:
    text = line.decode("utf-8", "replace")
    if "\ufffd" not in text:
        return text
    is_mostly_text = text.count("\ufffd") <= _MOST_UNREADABLE * len(text)
    return line.decode("utf-8", "backslashreplace") if is_mostly_text else line[:_LONGEST_LINE].hex(" ")


def _place(error: str | None) -> tuple[str, int | None]:
    """Return which row or line a reason names: ("row", 3) for "Row 3: ..."."""
    found = _PLACE.search(error or "")
    return (found.group(1).lower(), int(found.group(2))) if found else ("", None)


def _first(mark: int | None, count: int) -> int:
    if mark is None or mark > count:
        return 1
    return max(1, mark - _BEFORE)


def _shown(text: str, longest: int) -> str:
    """Leave out what a browser cannot show, and cut what is long."""
    return "".join(sign if sign.isprintable() else "\u00b7" for sign in text.replace("\t", "  ")[:longest])


def _table(lines: list[str], mark: int | None, *, is_line: bool) -> dict[str, Any] | None:
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=separator_of(lines))
    rows, ends = [], []  # with the line each of them ends in: a cell can hold several lines, and blank ones are no row
    try:
        for row in reader:
            if row:
                rows.append(row)
                ends.append(reader.line_num)
    except csv.Error:
        return None
    if mark is not None and is_line:
        mark = bisect_left(ends, mark) or None  # The names of the columns are no row.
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
    """Read a sound piece by piece. All of it as numbers would take many times the size of the file."""
    try:
        with wave.open(io.BytesIO(data)) as sound:
            _, width, rate, count = sound.getparams()[:4]
            if rate < 1 or count < 1:
                return None
            curve = []
            borders = np.linspace(0, count, min(_POINTS, count) + 1).astype(int)
            for begin, end in pairwise(borders):
                low, high = _range_of(sound, int(end - begin), width)
                curve.append([round(low, 6), round(high, 6)])
    except (wave.Error, EOFError, ValueError):
        return None
    return {"kind": "sound", "seconds": round(count / rate, 3), "curve": curve}


def _range_of(sound: wave.Wave_read, count: int, width: int) -> tuple[float, float]:
    low, high = 1.0, -1.0
    while count > 0:
        raw = sound.readframes(min(count, _AT_ONCE))
        if not raw:
            raise EOFError  # The file ends before it said it would.
        samples = numbers_in(raw, width)
        low, high = min(low, float(samples.min())), max(high, float(samples.max()))
        count -= _AT_ONCE
    return low, high


def _pieces(values: np.ndarray[Any, np.dtype[np.float64]]) -> list[list[float]]:
    parts = np.array_split(values, min(_POINTS, len(values)))
    return [[round(float(part.min()), 6), round(float(part.max()), 6)] for part in parts]
