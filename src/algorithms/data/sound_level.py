"""Reads sound: how loud a recording is, and how much of it is silence."""

from __future__ import annotations

import io
import json
import math
import wave
from typing import TYPE_CHECKING, Any

import numpy as np

from src.algorithms.base import Processor
from src.algorithms.data.text import FileError
from src.algorithms.settings import Setting
from src.domain.evaluation import AggregationType
from src.domain.results import Artifact, Measurement, ProcessorResult

if TYPE_CHECKING:
    from collections.abc import Mapping

_PIECES_PER_SECOND = 50
_LOWEST = -120.0  # dB below full scale; digital silence has no level
_CLIPPED = 0.999


class SoundLevelProcessor(Processor):
    """Measures a WAV file. 0 dB is the loudest a file can be, so a level is negative."""

    name = "sound_level"
    version = "1.0.0"
    description = "Measures how loud a recording is, how much of it is silence, and whether it is cut off."
    files = (".wav",)
    settings = (Setting("silent_below", -45.0, "Level in dB below which a moment is silent", low=-120, high=0),)

    def run(self, data: bytes, settings: Mapping[str, Any]) -> ProcessorResult:
        """Measure one recording."""
        sound, rate = read_wave(data)
        if not len(sound):
            msg = "The recording is empty"
            raise FileError(msg)
        size = max(1, rate // _PIECES_PER_SECOND)
        pieces = np.array_split(sound, max(1, len(sound) // size))
        levels = np.array([_level(piece) for piece in pieces])
        loudness = _level(sound)
        silence = 100 * float(np.mean(levels < self.values(settings)["silent_below"]))
        seconds = len(sound) / rate
        report = {"seconds": round(seconds, 3), "loudness_db": round(loudness, 2), "silence_percent": round(silence, 2)}
        numbers = AggregationType.STATS | AggregationType.HISTOGRAM
        return ProcessorResult(
            metrics={
                "loudness": Measurement(loudness, numbers, {"unit": "dB"}),
                "silence": Measurement(silence, numbers, {"unit": "%"}),
                "seconds": Measurement(seconds, numbers, {"unit": "s"}),
                "is_cut_off": Measurement(bool(np.abs(sound).max() >= _CLIPPED), AggregationType.RATE),
            },
            artifacts=(Artifact("report.json", "application/json", json.dumps(report, indent=2).encode()),),
        )


def read_wave(data: bytes) -> tuple[np.ndarray[Any, np.dtype[np.float64]], int]:
    """Return the samples between -1 and 1, the middle of all channels, and how many there are in a second.

    Raises:
        FileError: When the file is no WAV file, is cut off, or is compressed

    """
    try:
        with wave.open(io.BytesIO(data)) as sound:
            channels, width, rate, count = sound.getparams()[:4]
            raw = sound.readframes(count)
    except (wave.Error, EOFError) as error:
        msg = f"This is no WAV file that can be read: {error or 'it ends too early'}"
        raise FileError(msg) from error
    if rate < 1:
        msg = "The recording does not say how fast it was sampled"
        raise FileError(msg)
    if len(raw) < count * channels * width:
        msg = f"The recording ends too early: {len(raw) // (channels * width):,} of {count:,} samples"
        raise FileError(msg)
    return numbers_in(raw, width).reshape(-1, channels).mean(axis=1), rate


def numbers_in(raw: bytes, width: int) -> np.ndarray[Any, np.dtype[np.float64]]:
    """Return samples of 1 to 4 bytes as numbers between -1 and 1."""
    if width == 1:  # the only width without a sign
        samples = (np.frombuffer(raw, np.uint8).astype(np.float64) - 128) / 128
    elif width == 3:
        padded = np.zeros((len(raw) // 3, 4), np.uint8)
        padded[:, 1:] = np.frombuffer(raw, np.uint8).reshape(-1, 3)
        samples = padded.view("<i4")[:, 0] / 2**31
    else:
        samples = np.frombuffer(raw, f"<i{width}") / 2 ** (8 * width - 1)
    return np.asarray(samples)


def _level(samples: np.ndarray[Any, np.dtype[np.float64]]) -> float:
    power = float(np.mean(samples**2))
    return max(_LOWEST, 10 * math.log10(power)) if power > 0 else _LOWEST
