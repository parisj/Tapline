"""What was processed is remembered on disk, and nothing about that file can stop the pipeline."""

from __future__ import annotations

import os
import sqlite3
import stat
import threading
from pathlib import Path

import pytest

from src.ingest.__main__ import main
from src.ingest.memory import FileState, IngestMemory, KnownFile, forget

STATE = FileState(size=10, changed_at=1_700_000_000_123_456_789)


def known(name: str = "a.png", content: str = "aa" * 32, state: FileState = STATE) -> KnownFile:
    return KnownFile(path=f"/inbox/{name}", state=state, content=content)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "ingest.db"


class TestRemembering:
    def test_a_file_and_its_content_are_known_after_a_restart(self, path: Path) -> None:
        memory = IngestMemory(path)
        memory.remember("inbox", [known()])
        memory.close()

        after = IngestMemory(path)

        assert after.knows_file("inbox", "/inbox/a.png", STATE)
        assert after.knows_content("inbox", "aa" * 32)

    def test_another_size_time_or_folder_is_not_known(self, path: Path) -> None:
        memory = IngestMemory(path)
        memory.remember("inbox", [known()])

        assert not memory.knows_file("inbox", "/inbox/a.png", STATE._replace(size=11))
        assert not memory.knows_file("inbox", "/inbox/a.png", STATE._replace(changed_at=STATE.changed_at + 1))
        assert not memory.knows_file("outbox", "/inbox/a.png", STATE)
        assert not memory.knows_content("outbox", "aa" * 32)

    def test_a_name_that_is_not_utf8_can_be_remembered(self, path: Path) -> None:
        name = os.fsdecode(b"/inbox/caf\xe9.png")
        memory = IngestMemory(path)

        memory.remember("inbox", [KnownFile(name, STATE, "bb" * 32)])

        assert memory.knows_file("inbox", name, STATE)

    def test_the_file_is_readable_by_its_owner_only(self, path: Path) -> None:
        IngestMemory(path)

        assert stat.S_IMODE(path.stat().st_mode) == 0o600

    def test_threads_share_one_connection(self, path: Path) -> None:
        memory = IngestMemory(path)

        def work(number: int) -> None:
            for i in range(50):
                memory.remember("inbox", [known(f"{number}-{i}.png", f"{number:032x}{i:032x}")])

        threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)

        assert all(memory.knows_content("inbox", f"{n:032x}{i:032x}") for n in range(4) for i in range(50))


class TestTrouble:
    def test_a_broken_file_is_put_aside_and_said(self, path: Path, caplog: pytest.LogCaptureFixture) -> None:
        path.parent.mkdir()
        path.write_bytes(b"this is no database, whatever its name says" * 100)

        memory = IngestMemory(path)
        memory.remember("inbox", [known()])
        memory.close()

        assert "ingest.db" in caplog.text
        assert "processed again" in caplog.text
        assert path.with_name("ingest.db.broken").read_bytes().startswith(b"this is no database")
        assert IngestMemory(path).knows_content("inbox", "aa" * 32)

    def test_a_file_that_breaks_while_the_pipeline_runs_does_not_end_it(
        self, path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        IngestMemory(path).close()
        size = path.stat().st_size
        path.write_bytes(path.read_bytes()[:4096] + b"\xff" * (size - 4096))
        memory = IngestMemory(path)

        assert not memory.knows_content("inbox", "aa" * 32)
        memory.remember("inbox", [known()])

        assert memory.knows_content("inbox", "aa" * 32)
        assert "processed again" in caplog.text
        memory.close()
        assert IngestMemory(path).knows_content("inbox", "aa" * 32)

    def test_a_format_of_another_version_is_put_aside(self, path: Path) -> None:
        path.parent.mkdir()
        database = sqlite3.connect(path)
        database.execute("PRAGMA user_version = 99")
        database.close()

        IngestMemory(path).remember("inbox", [known()])

        assert path.with_name("ingest.db.broken").exists()

    def test_without_a_place_to_write_the_pipeline_works_and_says_what_it_means(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        (tmp_path / "data").write_text("a file where the directory should be")

        memory = IngestMemory(tmp_path / "data" / "ingest.db")
        memory.remember("inbox", [known()])

        assert memory.knows_content("inbox", "aa" * 32)
        assert "after a restart" in caplog.text

    def test_what_could_not_be_saved_is_known_and_saved_later(
        self, path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("src.ingest.memory._WAIT_SECONDS", 0.05)
        memory = IngestMemory(path)
        other = sqlite3.connect(path, isolation_level=None)
        other.execute("BEGIN IMMEDIATE")

        memory.remember("inbox", [known()])
        memory.refresh()
        assert memory.knows_content("inbox", "aa" * 32)
        assert caplog.text.count("could not be saved") == 1

        other.execute("ROLLBACK")
        other.close()
        memory.refresh()
        memory.close()
        assert IngestMemory(path).knows_content("inbox", "aa" * 32)


class TestForgetting:
    def test_a_running_pipeline_notices_that_a_folder_was_forgotten(self, path: Path) -> None:
        memory = IngestMemory(path)
        memory.remember("inbox", [known(), known("b.png", "bb" * 32)])
        memory.remember("outbox", [known()])
        assert not memory.refresh()

        assert forget(path, "inbox") == 2

        assert memory.refresh()
        assert not memory.refresh()
        assert not memory.knows_file("inbox", "/inbox/a.png", STATE)
        assert not memory.knows_content("inbox", "aa" * 32)
        assert memory.knows_content("outbox", "aa" * 32)


class TestCommand:
    @pytest.fixture(autouse=True)
    def _data(self, path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TAPLINE_DATA_DIR", str(path.parent))

    def test_it_forgets_the_folder_and_says_what_happens_next(
        self, path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        memory = IngestMemory(path)
        memory.remember("blob_detection", [known()])

        assert main(["blob_detection"]) == 0

        said = capsys.readouterr().out
        assert "1 file" in said
        assert "input/blob_detection" in said
        assert not memory.knows_content("blob_detection", "aa" * 32)

    def test_a_folder_nobody_watches_is_refused_with_the_names_of_the_others(
        self, path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        IngestMemory(path)

        assert main(["blob"]) == 1

        assert "blob_detection" in capsys.readouterr().err

    def test_without_a_memory_there_is_nothing_to_forget_and_none_is_made(
        self, path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["blob_detection"]) == 1

        assert "Nothing is remembered" in capsys.readouterr().err
        assert not path.exists()

    def test_a_broken_memory_is_reported_and_left_alone(self, path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        path.parent.mkdir()
        path.write_bytes(b"broken" * 1000)

        assert main(["blob_detection"]) == 1

        assert "restart" in capsys.readouterr().err.lower()
        assert path.read_bytes() == b"broken" * 1000
