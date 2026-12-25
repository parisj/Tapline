"""Reads the texts and tables a processor gets. A file that cannot be read fails its task and says where."""

from __future__ import annotations

import csv
import io

EMPTY = frozenset({"", "-", "\u2013", "null", "none", "nan"})


class FileError(ValueError):
    """The file cannot be used. The message names the line or the row, and the dashboard marks it."""


def decode_lines(data: bytes) -> list[str]:
    """Return the lines of a text in UTF-8.

    Raises:
        FileError: When the file is empty or a line is no text

    """
    if not data.strip():
        msg = "The file is empty"
        raise FileError(msg)
    try:
        return data.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError as error:
        line = data[: error.start].count(b"\n") + 1
        msg = f"Line {line} is not valid UTF-8"
        raise FileError(msg) from error


def decode_table(data: bytes) -> tuple[list[str], list[list[str]]]:
    """Return the names of the columns and the rows of a CSV file, whichever sign separates them.

    Raises:
        FileError: When there is no table in the file, or a row has more cells than there are columns

    """
    text = "\n".join(decode_lines(data))
    separator = max(",;\t", key=text.partition("\n")[0].count)
    names, *rows = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(text), delimiter=separator) if row]
    if not rows:
        msg = "The table has no rows"
        raise FileError(msg)
    for number, row in enumerate(rows, 1):
        if len(row) > len(names):
            msg = f"Row {number} has {len(row)} cells, and there are {len(names)} columns"
            raise FileError(msg)
        row.extend([""] * (len(names) - len(row)))
    return names, rows


def number_in(cell: str) -> float | None:
    """Return the number in a cell, or None when it holds something else."""
    try:
        return float(cell)
    except ValueError:
        return None


def is_empty(cell: str) -> bool:
    """Say whether a cell stands for a value that is missing."""
    return cell.lower() in EMPTY
