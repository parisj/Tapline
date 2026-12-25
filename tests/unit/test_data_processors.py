"""Processors for tables, logs, vibration and sound. Their numbers are compared with ones made another way."""

from __future__ import annotations

import io
import json
import math
import wave
from typing import Any

import numpy as np
import pytest

from src.algorithms.data.log_scan import LogScanProcessor
from src.algorithms.data.sound_level import SoundLevelProcessor, read_wave
from src.algorithms.data.table_check import TableCheckProcessor
from src.algorithms.data.text import FileError
from src.algorithms.data.vibration import VibrationProcessor


def measured(processor: Any, data: bytes, settings: dict[str, Any] | None = None) -> dict[str, Any]:
    result = processor.run(data, settings or {})
    json.loads(result.artifacts[0].data)
    return {name: one.value for name, one in result.metrics.items()}


def sound(samples: np.ndarray, width: int = 2, channels: int = 1, rate: int = 8000) -> bytes:
    output = io.BytesIO()
    whole = np.round(np.asarray(samples) * (2 ** (8 * width - 1) - 1)).astype(np.int64)
    if width == 1:
        whole += 128
    raw = whole.astype("<i8").view(np.uint8).reshape(-1, 8)[:, :width].tobytes()
    with wave.open(output, "wb") as file:
        file.setparams((channels, width, rate, 0, "NONE", ""))
        file.writeframes(raw)
    return output.getvalue()


class TestTable:
    def test_what_is_missing_is_a_share_of_all_cells(self) -> None:
        found = measured(TableCheckProcessor(), b"time,value,lot\n1,2.5,A\n2,,B\n3,4,\n4,-,C\n")

        assert found == {"missing_values": 25.0, "rows": 4, "is_complete": False}

    @pytest.mark.parametrize("sign", [";", "\t", ","])
    def test_the_sign_between_the_cells_is_found(self, sign: str) -> None:
        table = "\n".join(sign.join(row) for row in (("a", "b"), ("1", "x"), ("2", "y"))).encode()

        assert measured(TableCheckProcessor(), table)["rows"] == 2

    def test_a_text_among_numbers_names_its_row_and_can_be_allowed(self) -> None:
        table = b"value\n1\n2\nn/a\n4\n"

        with pytest.raises(FileError, match='Row 3: "n/a" in value is not a number'):
            TableCheckProcessor().run(table, {})
        assert measured(TableCheckProcessor(), table, {"refuse_text": False})["missing_values"] == 0

    def test_a_short_row_misses_its_last_cells_and_a_long_one_is_wrong(self) -> None:
        assert measured(TableCheckProcessor(), b"a,b\n1\n")["missing_values"] == 50
        with pytest.raises(FileError, match="Row 1 has 3 cells, and there are 2 columns"):
            TableCheckProcessor().run(b"a,b\n1,2,3\n", {})

    def test_a_blank_first_line_does_not_hide_the_separator(self) -> None:
        assert measured(TableCheckProcessor(), b"\na;b\n1;\n;2\n")["missing_values"] == 50

    def test_a_quote_that_is_never_closed_is_no_table(self) -> None:
        with pytest.raises(FileError, match=r"^Line \d"):
            TableCheckProcessor().run(b'a,b\n1,2\n"x,3\n4,5\n', {"refuse_text": False})

    @pytest.mark.parametrize("data", [b"", b"  \n", b"\xef\xbb\xbf", b"only,names\n"])
    def test_without_rows_there_is_nothing_to_check(self, data: bytes) -> None:
        with pytest.raises(FileError):
            TableCheckProcessor().run(data, {})


class TestLog:
    def test_errors_are_counted_per_thousand_lines(self) -> None:
        log = b"INFO ok\n" * 997 + b"ERROR timeout after 30 s\nERROR timeout after 31 s\n\nFATAL disk\n"

        result = LogScanProcessor().run(log, {})

        assert result.metrics is not None
        assert result.metrics["errors_per_1000"].value == pytest.approx(3)
        assert result.metrics["is_quiet"].value is True
        report = json.loads(result.artifacts[0].data or b"")
        assert report["most_frequent"][0] == {"text": "ERROR timeout after 0 s", "count": 2}

    def test_only_whole_words_count(self) -> None:
        assert measured(LogScanProcessor(), b"NOERROR\nERRORS\n")["errors_per_1000"] == 0

    def test_words_may_have_signs_at_their_ends(self) -> None:
        log = b"[E] disk\nERROR: net\nfine\nfine\n"

        assert measured(LogScanProcessor(), log, {"words": ["[E]", "ERROR:"]})["errors_per_1000"] == 500

    def test_a_line_that_is_no_text_is_named(self) -> None:
        with pytest.raises(FileError, match="Line 2 is not valid UTF-8"):
            LogScanProcessor().run(b"fine\n\xff\xfe\n", {})


class TestVibration:
    def test_level_and_frequency_of_a_sine(self) -> None:
        time = np.arange(2000) / 1000
        signal = 3 + 2 * np.sin(2 * np.pi * 50 * time)
        table = "time,speed\n" + "\n".join(f"{t},{value}" for t, value in zip(time, signal, strict=True))

        found = measured(VibrationProcessor(), table.encode())

        assert found["vibration_level"] == pytest.approx(math.sqrt(2), rel=1e-6)
        assert found["main_frequency"] == pytest.approx(50, abs=0.5)

    def test_what_stands_still_has_no_frequency(self) -> None:
        for value in (b"1\n", b"0.1\n"):  # The mean of 0.1 is not exactly 0.1.
            found = measured(VibrationProcessor(), b"v\n" + value * 1000)
            assert "main_frequency" not in found
            assert found["vibration_level"] == 0

    def test_a_column_can_be_chosen(self) -> None:
        rows = "\n".join(f"{i % 2},9" for i in range(20))

        assert measured(VibrationProcessor(), f"x,y\n{rows}".encode(), {"column": "x"})["vibration_level"] == 0.5
        with pytest.raises(FileError, match="There is no column z"):
            VibrationProcessor().run(f"x,y\n{rows}".encode(), {"column": "z"})

    @pytest.mark.parametrize(("cell", "reason"), [("n/a", 'Row 17: "n/a"'), ("inf", 'Row 17: "inf"')])
    def test_a_sample_that_is_no_number_is_named(self, cell: str, reason: str) -> None:
        with pytest.raises(FileError, match=reason):
            VibrationProcessor().run(b"v\n" + b"1\n" * 16 + cell.encode(), {})

    def test_too_few_samples_are_refused(self) -> None:
        with pytest.raises(FileError, match="3 samples are too few"):
            VibrationProcessor().run(b"v\n1\n2\n3\n", {})


class TestSound:
    @pytest.mark.parametrize("width", [1, 2, 3, 4])
    def test_the_level_of_a_sine_is_3_db_below_its_peak(self, width: int) -> None:
        wave_of_a_second = 0.5 * np.sin(2 * np.pi * 200 * np.arange(8000) / 8000)

        found = measured(SoundLevelProcessor(), sound(wave_of_a_second, width))

        assert found["loudness"] == pytest.approx(20 * math.log10(0.5 / math.sqrt(2)), abs=0.1)
        assert (found["seconds"], found["silence"], found["is_cut_off"]) == (1, 0, False)

    def test_half_of_a_recording_is_silence(self) -> None:
        half = np.concatenate([np.zeros(4000), np.sin(np.arange(4000))])

        found = measured(SoundLevelProcessor(), sound(half))

        assert found["silence"] == pytest.approx(50, abs=2)
        assert found["is_cut_off"] is True

    def test_channels_are_joined(self) -> None:
        samples, rate = read_wave(sound(np.array([0.5, -0.5, 0.5, 0.5]), channels=2))

        assert rate == 8000
        assert samples == pytest.approx([0, 0.5], abs=1e-3)

    def test_a_file_that_ends_early_or_is_something_else_fails(self) -> None:
        with pytest.raises(FileError, match=r"ends too early: 10 of 100 samples"):
            SoundLevelProcessor().run(sound(np.zeros(100))[:-180], {})
        with pytest.raises(FileError, match="no WAV file"):
            SoundLevelProcessor().run(b"RIFFxxxxWAVE", {})
        no_rate = bytearray(sound(np.zeros(100)))
        no_rate[24:28] = bytes(4)
        with pytest.raises(FileError, match="how fast"):
            SoundLevelProcessor().run(bytes(no_rate), {})
        with pytest.raises(FileError, match="is empty"):
            SoundLevelProcessor().run(sound(np.zeros(0)), {})
