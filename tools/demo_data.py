"""Made-up tables, logs, vibration and sound for the demo. What is measured in them comes from the real processors."""

from __future__ import annotations

import io
import wave
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import numpy as np

from src.algorithms.registry import build_default_registry

ENDINGS = {"vibration": "csv", "table_check": "csv", "log_scan": "log", "sound_level": "wav"}
_USUAL = {"vibration": 2.4, "table_check": 1.6, "log_scan": 14.0, "sound_level": -24.0}
_LEVELS = 80  # different files between nothing and twice the usual
_RATE = 8000
_TALK = ("GET /health 200", "worker 4 ready", "cache miss", "session closed", "queue is empty", "GET /orders 200")
_WRONG = ("ERROR timeout after 30 s", "ERROR no answer from the database", "CRITICAL disk is 97 % full")


@dataclass(frozen=True)
class Made:
    """A file, and what its processor says about it: measurements and a report, or why it failed."""

    content: bytes
    values: dict[str, Any]
    report: bytes
    error: str | None


def level_of(factor: float) -> int:
    """Return which of the files stands for a value that is ``factor`` times the usual one."""
    return max(1, min(2 * _LEVELS, round(factor * _LEVELS)))


@lru_cache(maxsize=2000)
def made(processor: str, level: int, seed: int, *, is_broken: bool) -> Made:
    """Return a file and what comes out when it is processed. The same numbers give the same file."""
    rng = np.random.default_rng([level, seed, *processor.encode()])
    content = _CONTENT[processor](rng, _USUAL[processor] * level / _LEVELS, is_broken)
    run = build_default_registry().create(processor, "1.0.0")
    try:
        result = run.run(content, {})
    except ValueError as error:
        return Made(content, {}, b"", str(error))
    values = {name: one.value for name, one in (result.metrics or {}).items()}
    return Made(content, values, result.artifacts[0].data or b"", None)


def _vibration(rng: np.random.Generator, level: float, is_broken: bool) -> bytes:
    time = np.arange(480) / 1000
    swell = 1 + 0.35 * np.sin(2 * np.pi * 3 * time + rng.uniform(0, 6))
    signal = np.sin(2 * np.pi * 48 * time) * swell + 0.35 * np.sin(2 * np.pi * 131 * time) + rng.normal(0, 0.22, 480)
    signal *= level / np.sqrt(np.mean((signal - signal.mean()) ** 2))
    cells = [f"{value:.3f}" for value in signal]
    if is_broken:
        cells[4] = "overload"
    return ("time,speed\n" + "\n".join(f"{t:.3f},{cell}" for t, cell in zip(time, cells, strict=True))).encode()


def _table(rng: np.random.Generator, level: float, is_broken: bool) -> bytes:
    rows = []
    for i in range(60):
        cells = [f"{8 + i // 60:02}:{i % 60:02}", f"{rng.normal(21.4, 0.8):.2f}", f"{rng.normal(7.1, 0.1):.2f}"]
        cells = [
            cells[0],
            *("" if rng.random() < level / 75 else cell for cell in cells[1:]),
            f"{rng.integers(1000, 9999)}",
        ]
        rows.append(cells)
    if is_broken:
        rows[2][1] = "n/a"
    return "\n".join(",".join(row) for row in [["time", "temperature", "ph", "sample"], *rows]).encode()


def _log(rng: np.random.Generator, level: float, is_broken: bool) -> bytes:
    lines = []
    for i in range(400):
        is_wrong = rng.random() < level / 1000
        text = _WRONG[rng.integers(len(_WRONG))] if is_wrong else f"INFO {_TALK[rng.integers(len(_TALK))]}"
        lines.append(f"08:{i // 60:02}:{i % 60:02} {text}".encode())
    if is_broken:
        lines[0] = bytes(rng.integers(128, 255, 30, dtype=np.uint8))
    return b"\n".join(lines)


def _sound(rng: np.random.Generator, level: float, is_broken: bool) -> bytes:
    """Somebody talks: words of different length and loudness with pauses between them."""
    count = 3 * _RATE
    voice = np.zeros(count)
    at = int(rng.integers(0, 1200))
    while at < count:
        length = int(rng.integers(1200, 4200))
        time = np.arange(min(length, count - at)) / _RATE
        shape = np.sin(np.pi * np.linspace(0, 1, len(time))) ** 0.6
        voice[at : at + len(time)] = shape * rng.uniform(0.4, 1) * np.sin(2 * np.pi * rng.uniform(110, 220) * time)
        at += length + int(rng.integers(300, 1800))
    voice += rng.normal(0, 0.004, count)
    voice *= 10 ** (level / 20) / np.sqrt(np.mean(voice**2))
    output = io.BytesIO()
    with wave.open(output, "wb") as file:
        file.setparams((1, 2, _RATE, 0, "NONE", ""))
        file.writeframes((np.clip(voice, -1, 1) * 32767).astype("<i2").tobytes())
    content = output.getvalue()
    return content[: len(content) // 3] if is_broken else content


_CONTENT: dict[str, Callable[[np.random.Generator, float, bool], bytes]] = {
    "vibration": _vibration,
    "table_check": _table,
    "log_scan": _log,
    "sound_level": _sound,
}
