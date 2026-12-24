"""`--fail-on-skip`, with which CI notices when a test did not reach its services."""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

SKIPPED = "import pytest\n\ndef test_a():\n    pytest.skip('no Kafka')\n"
MODULE_SKIPPED = "import pytest\n\npytest.skip('no Kafka', allow_module_level=True)\n"
PASSED = "def test_a():\n    pass\n"


@pytest.mark.parametrize(
    ("test", "flags", "code"),
    [
        pytest.param(SKIPPED, ["--fail-on-skip"], 1, id="a skipped test fails the run"),
        pytest.param(MODULE_SKIPPED + PASSED, ["--fail-on-skip"], 1, id="so does a skipped file"),
        pytest.param(PASSED, ["--fail-on-skip"], 0, id="nothing skipped"),
        pytest.param(SKIPPED, [], 0, id="without the flag a skip is fine"),
    ],
)
def test_the_exit_code(tmp_path: Path, test: str, flags: list[str], code: int) -> None:
    (tmp_path / "test_it.py").write_text(test)
    (tmp_path / "test_other.py").write_text(PASSED)
    command = [sys.executable, "-m", "pytest", "-p", "tests.conftest", "-p", "no:cacheprovider", *flags, str(tmp_path)]

    run = subprocess.run(command, capture_output=True, text=True, check=False)

    assert run.returncode == code, run.stdout + run.stderr
    assert ("no Kafka" in run.stdout) == (code == 1)
