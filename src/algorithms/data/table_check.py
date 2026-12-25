"""Checks tables: whether something is missing, and whether a column of numbers holds numbers."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from src.algorithms.base import Processor
from src.algorithms.data.text import FileError, decode_table, is_empty, number_in
from src.algorithms.settings import Setting
from src.domain.evaluation import AggregationType
from src.domain.results import Artifact, Measurement, ProcessorResult

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

_MOSTLY = 0.5  # of the cells that are not empty


class TableCheckProcessor(Processor):
    """Counts what is missing in a CSV file and sums up its columns of numbers."""

    name = "table_check"
    version = "1.0.0"
    description = "Counts missing values in a table and checks that columns of numbers hold numbers."
    files = (".csv", ".tsv")
    settings = (
        Setting("complete_below", 5.0, "Share of missing values in percent below which a table is complete", 0, 100),
        Setting("refuse_text", default=True, meaning="A text in a column of numbers fails the file"),
    )

    def run(self, data: bytes, settings: Mapping[str, Any]) -> ProcessorResult:
        """Measure one table."""
        options = self.values(settings)
        names, rows = decode_table(data)
        columns = [_describe(name, [row[i] for row in rows]) for i, name in enumerate(names)]
        if options["refuse_text"]:
            _require_numbers(columns, rows)
        missing = 100 * sum(column["missing"] for column in columns) / (len(names) * len(rows))
        report = {"rows": len(rows), "missing_percent": round(missing, 3), "columns": columns}
        numbers = AggregationType.STATS | AggregationType.HISTOGRAM
        return ProcessorResult(
            metrics={
                "missing_values": Measurement(missing, numbers, {"unit": "%"}),
                "rows": Measurement(len(rows), numbers),
                "is_complete": Measurement(missing < options["complete_below"], AggregationType.RATE),
            },
            artifacts=(Artifact("report.json", "application/json", json.dumps(report, indent=2).encode()),),
        )


def _describe(name: str, cells: Sequence[str]) -> dict[str, Any]:
    known = [cell for cell in cells if not is_empty(cell)]
    numbers = [value for cell in known if (value := number_in(cell)) is not None]
    column: dict[str, Any] = {"name": name, "missing": len(cells) - len(known), "is_number": False}
    if known and len(numbers) / len(known) > _MOSTLY:
        mean = sum(numbers) / len(numbers)
        column |= {"is_number": True, "min": min(numbers), "mean": round(mean, 6), "max": max(numbers)}
    return column


def _require_numbers(columns: Sequence[Mapping[str, Any]], rows: Sequence[Sequence[str]]) -> None:
    """Raise for the first cell that is neither empty nor a number although its column holds numbers."""
    for number, row in enumerate(rows, 1):
        for column, cell in zip(columns, row, strict=True):
            if column["is_number"] and not is_empty(cell) and number_in(cell) is None:
                msg = f'Row {number}: "{cell[:40]}" in {column["name"]} is not a number'
                raise FileError(msg)
