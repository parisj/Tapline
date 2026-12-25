"""Reads logs: how many of their lines report an error."""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import TYPE_CHECKING, Any

from src.algorithms.base import Processor
from src.algorithms.data.text import decode_lines
from src.algorithms.settings import Setting
from src.domain.evaluation import AggregationType
from src.domain.results import Artifact, Measurement, ProcessorResult

if TYPE_CHECKING:
    from collections.abc import Mapping

_MOST = 20
_CHANGES = re.compile(r"\d+")


class LogScanProcessor(Processor):
    """Counts the lines of a log that hold one of a few words."""

    name = "log_scan"
    version = "1.0.0"
    description = "Counts the lines of a log that report an error, and names the most frequent ones."
    files = (".log", ".txt")
    settings = (
        Setting("words", ("ERROR", "CRITICAL", "FATAL"), "Words that make a line an error"),
        Setting("quiet_below", 10.0, "Errors per 1,000 lines below which a log is quiet", low=0, high=1000),
    )

    def run(self, data: bytes, settings: Mapping[str, Any]) -> ProcessorResult:
        """Measure one log."""
        options = self.values(settings)
        lines = [line for line in decode_lines(data) if line.strip()]
        wanted = re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, options['words']))})(?!\w)")
        found = [line for line in lines if options["words"] and wanted.search(line)]
        share = 1000 * len(found) / len(lines)
        # Times and numbers differ from line to line. Without them the same error is the same text.
        kinds = Counter(_CHANGES.sub("0", line[wanted.search(line).start() :]) for line in found)  # type: ignore[union-attr]
        report = {
            "lines": len(lines),
            "errors": len(found),
            "most_frequent": [{"text": text[:200], "count": count} for text, count in kinds.most_common(_MOST)],
        }
        numbers = AggregationType.STATS | AggregationType.HISTOGRAM
        return ProcessorResult(
            metrics={
                "errors_per_1000": Measurement(share, numbers),
                "lines": Measurement(len(lines), numbers),
                "is_quiet": Measurement(share < options["quiet_below"], AggregationType.RATE),
            },
            artifacts=(Artifact("report.json", "application/json", json.dumps(report, indent=2).encode()),),
        )
