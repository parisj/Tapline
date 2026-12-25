"""Reads recordings of a sensor: how strong something vibrates, and how fast."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import numpy as np

from src.algorithms.base import Processor
from src.algorithms.data.text import FileError, decode_table, number_in
from src.algorithms.settings import Setting
from src.domain.evaluation import AggregationType
from src.domain.results import Artifact, Measurement, ProcessorResult

if TYPE_CHECKING:
    from collections.abc import Mapping

_FEWEST = 16
_ROUNDING = 1e-9  # of the largest value: less is what computing leaves behind, and no movement


class VibrationProcessor(Processor):
    """Measures one column of a CSV file as a signal that was sampled at equal times."""

    name = "vibration"
    version = "1.0.0"
    description = "Measures how strong and how fast a sensor vibrates, from a table with one row per sample."
    files = (".csv", ".tsv")
    leading = "vibration_level"
    settings = (
        Setting("samples_per_second", 1000.0, "How many rows are recorded in a second", low=0.001),
        Setting("column", "", "Name of the column to read; empty for the last one"),
        Setting("strong_above", 5.0, "Level above which a vibration counts as strong", low=0),
    )

    def run(self, data: bytes, settings: Mapping[str, Any]) -> ProcessorResult:
        """Measure one recording."""
        options = self.values(settings)
        names, rows = decode_table(data)
        if options["column"] and options["column"] not in names:
            msg = f"There is no column {options['column']}. There are {', '.join(names)[:200]}"
            raise FileError(msg)
        place = names.index(options["column"]) if options["column"] else len(names) - 1
        signal = np.array([_number(row[place], number) for number, row in enumerate(rows, 1)])
        if len(signal) < _FEWEST:
            msg = f"{len(signal)} samples are too few. At least {_FEWEST} are needed"
            raise FileError(msg)
        largest = float(np.abs(signal).max())
        signal = signal - signal.mean()
        level = float(np.sqrt(np.mean(signal**2)))
        if level <= _ROUNDING * largest:
            level = 0.0
        strength = np.abs(np.fft.rfft(signal * np.hanning(len(signal))))
        frequency = float(np.fft.rfftfreq(len(signal), 1 / options["samples_per_second"])[int(strength.argmax())])
        report = {"samples": len(signal), "level": round(level, 6), "peak": round(float(np.abs(signal).max()), 6)}
        numbers = AggregationType.STATS | AggregationType.HISTOGRAM
        metrics = {
            "vibration_level": Measurement(level, numbers, {"unit": "mm/s"}),
            "is_strong": Measurement(level > options["strong_above"], AggregationType.RATE),
        }
        if level > 0:  # Nothing that stands still has a frequency.
            metrics["main_frequency"] = Measurement(frequency, numbers, {"unit": "Hz"})
            report["main_frequency_hz"] = round(frequency, 3)
        return ProcessorResult(
            metrics=metrics,
            artifacts=(Artifact("report.json", "application/json", json.dumps(report, indent=2).encode()),),
        )


def _number(cell: str, row: int) -> float:
    value = number_in(cell)
    if value is None or not np.isfinite(value):
        msg = f'Row {row}: "{cell[:40]}" is not a number'
        raise FileError(msg)
    return value
