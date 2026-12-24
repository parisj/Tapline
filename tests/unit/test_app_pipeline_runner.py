"""Unit tests for src/app/pipeline_runner.py.

Characterization tests: mocks subprocess.Popen, signal.signal, atexit and
time.sleep, so the orchestration logic can be exercised
without actually spawning processes. `TestStoppingRealChildren` starts real ones.
"""

from __future__ import annotations

import signal
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

import src.app.pipeline_runner as runner
from src.flink.submit import FlinkJobError


@pytest.fixture(autouse=True)
def _reset_child_processes() -> None:
    """Ensure the module-level child process list is empty before each test."""
    runner._child_processes.clear()
    yield
    runner._child_processes.clear()


def _make_proc(pid: int = 1234, poll_result: object | None = None) -> MagicMock:
    """Construct a fake Popen-like object."""
    proc = MagicMock(spec=subprocess.Popen)
    proc.pid = pid
    proc.poll.return_value = poll_result
    proc.returncode = 0
    proc.stdout = MagicMock()
    return proc


class TestCleanupChildren:
    def test_terminates_running_processes(self) -> None:
        proc = _make_proc(pid=111, poll_result=None)  # still running
        runner._child_processes.append(proc)

        runner.cleanup_children()

        proc.terminate.assert_called_once()
        assert proc.wait.call_args.kwargs["timeout"] == pytest.approx(35, abs=1)
        proc.kill.assert_not_called()

    def test_skips_already_exited_processes(self) -> None:
        proc = _make_proc(pid=111, poll_result=0)  # already exited
        runner._child_processes.append(proc)

        runner.cleanup_children()

        proc.terminate.assert_not_called()

    def test_force_kills_on_wait_timeout(self) -> None:
        proc = _make_proc(pid=222, poll_result=None)
        proc.wait.side_effect = subprocess.TimeoutExpired(cmd="x", timeout=35)
        runner._child_processes.append(proc)

        runner.cleanup_children()

        proc.terminate.assert_called_once()
        proc.kill.assert_called_once()

    def test_handles_multiple_children(self) -> None:
        proc_a = _make_proc(pid=1, poll_result=None)
        proc_b = _make_proc(pid=2, poll_result=0)  # exited
        proc_c = _make_proc(pid=3, poll_result=None)
        runner._child_processes.extend([proc_a, proc_b, proc_c])

        runner.cleanup_children()

        proc_a.terminate.assert_called_once()
        proc_b.terminate.assert_not_called()
        proc_c.terminate.assert_called_once()


class TestStartProcess:
    def test_start_process_invokes_popen_and_tracks(self) -> None:
        fake_proc = _make_proc(pid=4242)

        with patch.object(runner.subprocess, "Popen", return_value=fake_proc) as mock_popen:
            result = runner.start_process("widget", ["python", "-m", "x"])

        assert result is fake_proc
        assert fake_proc in runner._child_processes
        mock_popen.assert_called_once_with(
            ["python", "-m", "x"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            bufsize=1,
        )

    def test_start_process_appends_to_child_processes(self) -> None:
        fake_proc_1 = _make_proc(pid=1)
        fake_proc_2 = _make_proc(pid=2)

        with patch.object(runner.subprocess, "Popen", side_effect=[fake_proc_1, fake_proc_2]):
            runner.start_process("a", ["cmd-a"])
            runner.start_process("b", ["cmd-b"])

        assert runner._child_processes == [fake_proc_1, fake_proc_2]


class TestForwardOutput:
    def test_forward_output_returns_when_stdout_none(self) -> None:
        proc = _make_proc()
        proc.stdout = None
        # Should not raise
        runner.forward_output(proc, "x")

    def test_forward_output_copies_every_line_with_its_prefix(self, capsys: pytest.CaptureFixture[str]) -> None:
        proc = _make_proc()
        proc.stdout = iter(["hello\n", "world\n"])

        runner.forward_output(proc, "PREFIX")

        assert capsys.readouterr().err == "[PREFIX] hello\n[PREFIX] world\n"


# Prints this many lines when asked to stop, waits, and ends with code 0
_CHILD = """
import signal, sys, time
def stop(*_):
    for i in range({lines}):
        print("last line" if i == {lines} - 1 else "x" * 200)
    sys.stdout.flush()
    time.sleep({seconds})
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
print("ready", flush=True)
while True:
    time.sleep(0.05)
"""


class TestStoppingRealChildren:
    def _start(self, name: str, lines: int, seconds: float) -> subprocess.Popen:
        return runner.start_process(name, [sys.executable, "-c", _CHILD.format(lines=lines, seconds=seconds)])

    def _wait_until_ready(self, capsys: pytest.CaptureFixture[str], count: int) -> None:
        output = ""
        deadline = time.monotonic() + 10
        while output.count("ready") < count:
            assert time.monotonic() < deadline
            output += capsys.readouterr().err
            time.sleep(0.01)

    def test_a_child_with_more_output_than_a_pipe_holds_can_stop(self, capsys: pytest.CaptureFixture[str]) -> None:
        child = self._start("talkative", lines=1000, seconds=0)
        self._wait_until_ready(capsys, 1)

        with patch.object(runner, "_STOP_GRACE_SEC", 5):
            runner.cleanup_children()

        assert child.returncode == 0
        assert "[talkative] last line" in capsys.readouterr().err

    def test_children_stop_at_the_same_time(self, capsys: pytest.CaptureFixture[str]) -> None:
        children = [self._start(f"child-{i}", lines=1, seconds=0.5) for i in range(3)]
        self._wait_until_ready(capsys, 3)

        with patch.object(runner, "_STOP_GRACE_SEC", 1.2):
            runner.cleanup_children()

        assert [child.returncode for child in children] == [0, 0, 0]


# Stands in for Python: `<this> -m src.app.main` ends as asked, the other two processes run until they are stopped
_PROCESSES = """#!/bin/sh
if [ "$2" = src.app.main ]; then
    i=0; while [ $i -lt 100 ]; do i=$((i + 1)); echo "line $i"; done
    echo "ValueError: broken" >&2
    {end}
fi
trap 'echo "stopped cleanly"; exit 0' TERM
while true; do sleep 0.05; done
"""

# The runner as `pixi run pipeline` starts it, with the stand-in instead of Python for its children
_START = (
    "import runpy, sys; sys.executable = sys.argv[1]; runpy.run_module('src.app.pipeline_runner', run_name='__main__')"
)


class TestEndOfThePipeline:
    @pytest.mark.parametrize(
        ("end", "code", "said"),
        [
            pytest.param("exit 3", 3, "exit code 3", id="an error"),
            pytest.param("kill -KILL $$", 137, "signal 9", id="killed"),
            pytest.param("exit 0", 1, "exit code 0", id="ended although nobody asked"),
        ],
    )
    def test_the_runner_shows_the_last_output_and_ends_with_an_error(
        self, tmp_path: Path, end: str, code: int, said: str
    ) -> None:
        stand_in = tmp_path / "python"
        stand_in.write_text(_PROCESSES.replace("{end}", end))
        stand_in.chmod(0o755)

        run = subprocess.run(
            [sys.executable, "-c", _START, str(stand_in)], capture_output=True, text=True, timeout=30, check=False
        )

        assert run.returncode == code, run.stderr
        # After the others have stopped, so that their last words do not hide it
        _, _, after = run.stderr.rpartition("stopped cleanly")
        assert said in after
        assert "line 100\n" in after
        assert "ValueError: broken\n" in after
        assert "line 1\n" not in after

    def test_a_stop_from_outside_is_no_error(self, tmp_path: Path) -> None:
        stand_in = tmp_path / "python"
        stand_in.write_text(
            _PROCESSES.replace("{end}", "echo ready; trap 'exit 0' TERM; while true; do sleep 0.05; done")
        )
        stand_in.chmod(0o755)

        with subprocess.Popen(
            [sys.executable, "-c", _START, str(stand_in)], stderr=subprocess.PIPE, text=True
        ) as process:
            assert process.stderr is not None
            assert any("ready" in line for line in process.stderr)
            process.send_signal(signal.SIGTERM)
            rest = process.stderr.read()

        assert process.returncode == 0, rest


class _LoopStopper:
    """Helper that flips main_proc's poll result after N iterations."""

    def __init__(self, proc: MagicMock, after_n: int) -> None:
        self.proc = proc
        self.after_n = after_n
        self.count = 0

    def __call__(self, _duration: float) -> None:
        self.count += 1
        if self.count >= self.after_n:
            self.proc.poll.return_value = 1  # Main pipeline "died" -> break loop


class TestMain:
    def test_main_python_aggregation_default(self) -> None:
        agg_proc = _make_proc(pid=100)
        sink_proc = _make_proc(pid=200)
        main_proc = _make_proc(pid=300)
        # main_proc.poll() will be flipped to 1 by _LoopStopper after one iteration

        with (
            patch.object(runner, "load_dotenv"),
            patch.object(runner, "load_observability_config"),
            patch.object(runner, "configure_logging"),
            patch.object(runner, "atexit") as mock_atexit,
            patch.object(runner.signal, "signal") as mock_signal,
            patch.dict(runner.os.environ, {}, clear=False),
            patch.object(
                runner,
                "start_process",
                side_effect=[agg_proc, sink_proc, main_proc],
            ) as mock_start,
            patch.object(runner.time, "sleep", side_effect=_LoopStopper(main_proc, after_n=2)),
            patch.object(runner, "cleanup_children") as mock_cleanup,
        ):
            # Ensure TAPLINE_USE_FLINK_SQL is not set to true
            runner.os.environ.pop("TAPLINE_USE_FLINK_SQL", None)
            runner.main()

        # 3 subprocesses launched (Python aggregation default path)
        assert mock_start.call_count == 3
        names = [c.args[0] for c in mock_start.call_args_list]
        assert names == ["python-aggregation", "aggregate-sink", "main-pipeline"]

        # Signal handlers registered
        registered = {c.args[0] for c in mock_signal.call_args_list}
        assert signal.SIGINT in registered
        assert signal.SIGTERM in registered

        # atexit cleanup registered with the (now mocked) cleanup_children
        mock_atexit.register.assert_called_once_with(mock_cleanup)
        # cleanup invoked in finally
        mock_cleanup.assert_called()

    def test_main_flink_sql_mode_success(self) -> None:
        sink_proc = _make_proc(pid=200)
        main_proc = _make_proc(pid=300)

        ensure_flink_mod = MagicMock()
        ensure_flink_mod.ensure_aggregation_job_running.return_value = True

        with (
            patch.object(runner, "load_dotenv"),
            patch.object(runner, "load_observability_config"),
            patch.object(runner, "configure_logging"),
            patch.object(runner, "atexit"),
            patch.object(runner.signal, "signal"),
            patch.dict(runner.os.environ, {"TAPLINE_USE_FLINK_SQL": "true"}),
            patch.dict(
                "sys.modules",
                {"src.flink.submit": ensure_flink_mod},
            ),
            patch.object(
                runner,
                "start_process",
                side_effect=[sink_proc, main_proc],
            ) as mock_start,
            patch.object(runner.time, "sleep", side_effect=_LoopStopper(main_proc, after_n=2)),
            patch.object(runner, "cleanup_children"),
        ):
            runner.main()

        # Only 2 subprocesses (no python-aggregation; Flink handles it)
        names = [c.args[0] for c in mock_start.call_args_list]
        assert names == ["aggregate-sink", "main-pipeline"]
        ensure_flink_mod.ensure_aggregation_job_running.assert_called_once()

    def test_main_flink_sql_mode_falls_back_when_not_running(self) -> None:
        """Then the aggregate sink must not wait for the job either: it reads the same variable."""
        modes: list[str] = []
        waiting = iter([_make_proc(pid=100), _make_proc(pid=200)])

        main_proc = _make_proc(pid=300)

        def start(_name: str, _command: list[str], *_: object) -> MagicMock:
            modes.append(runner.os.environ["TAPLINE_USE_FLINK_SQL"])
            return next(waiting, main_proc)

        ensure_flink_mod = MagicMock()
        ensure_flink_mod.ensure_aggregation_job_running.return_value = False

        with (
            patch.object(runner, "load_dotenv"),
            patch.object(runner, "load_observability_config"),
            patch.object(runner, "configure_logging"),
            patch.object(runner, "atexit"),
            patch.object(runner.signal, "signal"),
            patch.dict(runner.os.environ, {"TAPLINE_USE_FLINK_SQL": "true"}),
            patch.dict("sys.modules", {"src.flink.submit": ensure_flink_mod}),
            patch.object(
                runner,
                "start_process",
                side_effect=start,
            ) as mock_start,
            patch.object(runner.time, "sleep", side_effect=_LoopStopper(main_proc, after_n=2)),
            patch.object(runner, "cleanup_children"),
        ):
            runner.main()

        # Fell back to python-aggregation -> 3 start_process calls
        names = [c.args[0] for c in mock_start.call_args_list]
        assert names == ["python-aggregation", "aggregate-sink", "main-pipeline"]
        assert modes == ["false", "false", "false"]

    def test_nothing_starts_when_nobody_knows_whether_the_flink_job_runs(self) -> None:
        with (
            patch.object(runner, "load_dotenv"),
            patch.object(runner, "load_observability_config"),
            patch.object(runner, "configure_logging"),
            patch.object(runner, "atexit"),
            patch.object(runner.signal, "signal"),
            patch.dict(runner.os.environ, {"TAPLINE_USE_FLINK_SQL": "true"}),
            patch("src.flink.submit.ensure_aggregation_job_running", side_effect=FlinkJobError("cannot be cancelled")),
            patch.object(runner, "start_process") as start,
            pytest.raises(SystemExit) as ended,
        ):
            runner.main()

        assert ended.value.code == 1
        start.assert_not_called()

    def test_signal_handler_calls_cleanup_and_exits(self) -> None:
        """The locally defined signal_handler calls cleanup_children and sys.exit(0)."""
        main_proc = _make_proc(pid=300)
        captured_handler: dict[str, object] = {}

        def fake_signal(signum: int, handler: object) -> None:
            captured_handler.setdefault("handler", handler)

        with (
            patch.object(runner, "load_dotenv"),
            patch.object(runner, "load_observability_config"),
            patch.object(runner, "configure_logging"),
            patch.object(runner, "atexit"),
            patch.object(runner.signal, "signal", side_effect=fake_signal),
            patch.dict(runner.os.environ, {}, clear=False),
            patch.object(
                runner,
                "start_process",
                side_effect=[_make_proc(pid=1), _make_proc(pid=2), main_proc],
            ),
            patch.object(runner.time, "sleep", side_effect=_LoopStopper(main_proc, after_n=2)),
            patch.object(runner, "cleanup_children") as mock_cleanup,
        ):
            runner.os.environ.pop("TAPLINE_USE_FLINK_SQL", None)
            runner.main()

        # Now invoke the captured handler with sys.exit patched
        handler = captured_handler["handler"]
        with patch.object(runner.sys, "exit") as mock_exit:
            handler(signal.SIGINT, None)  # type: ignore[operator]

        mock_exit.assert_called_once_with(0)
        # cleanup_children invoked at least once from the handler
        assert mock_cleanup.call_count >= 1

    def test_main_restarts_dead_python_aggregation(self) -> None:
        """If python-aggregation exits unexpectedly, it should be restarted."""
        agg_proc_initial = _make_proc(pid=100, poll_result=None)
        sink_proc = _make_proc(pid=200)
        main_proc = _make_proc(pid=300, poll_result=None)
        agg_proc_restart = _make_proc(pid=101, poll_result=None)

        # Sequence of start_process returns
        start_returns = iter([agg_proc_initial, sink_proc, main_proc, agg_proc_restart])

        def fake_start(_name: str, _cmd: list[str], *_: object) -> MagicMock:
            proc = next(start_returns)
            runner._child_processes.append(proc)
            return proc

        # Iteration sequence:
        # iter 1: main alive, agg dies (poll=1), trigger restart
        # iter 2: main dies -> break
        call_count = {"n": 0}

        def fake_sleep(_duration: float) -> None:
            call_count["n"] += 1
            if call_count["n"] == 1:
                agg_proc_initial.poll.return_value = 1
                agg_proc_initial.returncode = 1
            elif call_count["n"] >= 2:
                main_proc.poll.return_value = 1

        with (
            patch.object(runner, "load_dotenv"),
            patch.object(runner, "load_observability_config"),
            patch.object(runner, "configure_logging"),
            patch.object(runner, "atexit"),
            patch.object(runner.signal, "signal"),
            patch.dict(runner.os.environ, {}, clear=False),
            patch.object(runner, "start_process", side_effect=fake_start) as mock_start,
            patch.object(runner.time, "sleep", side_effect=fake_sleep),
            patch.object(runner, "cleanup_children"),
        ):
            runner.os.environ.pop("TAPLINE_USE_FLINK_SQL", None)
            runner.main()

        # 3 initial + 1 restart = 4
        assert mock_start.call_count == 4
        # Final start_process call was for python-aggregation restart
        assert mock_start.call_args_list[-1].args[0] == "python-aggregation"

    def test_main_handles_keyboard_interrupt(self) -> None:
        """KeyboardInterrupt mid-loop should still trigger cleanup in finally."""
        main_proc = _make_proc(pid=300)

        # The first sleep is before the loop

        with (
            patch.object(runner, "load_dotenv"),
            patch.object(runner, "load_observability_config"),
            patch.object(runner, "configure_logging"),
            patch.object(runner, "atexit"),
            patch.object(runner.signal, "signal"),
            patch.dict(runner.os.environ, {}, clear=False),
            patch.object(
                runner,
                "start_process",
                side_effect=[_make_proc(pid=1), _make_proc(pid=2), main_proc],
            ),
            patch.object(runner.time, "sleep", side_effect=[None, KeyboardInterrupt]),
            patch.object(runner, "cleanup_children") as mock_cleanup,
        ):
            runner.os.environ.pop("TAPLINE_USE_FLINK_SQL", None)
            runner.main()

        # cleanup_children invoked from the `finally` block
        mock_cleanup.assert_called()


class TestRestarts:
    """A process that ends again and again must not keep the machine busy with starting it."""

    def test_the_first_time_is_at_once_and_then_the_pauses_get_longer(self) -> None:
        now = [0.0]
        restarts = runner.Restarts(clock=lambda: now[0])
        pauses = []
        for _ in range(9):
            ended = now[0]
            while not restarts.is_due():
                now[0] += 0.5
            pauses.append(now[0] - ended)

        assert pauses == [0, 1, 2, 4, 8, 16, 32, 60, 60]

    def test_after_a_minute_without_trouble_it_is_at_once_again(self) -> None:
        now = [0.0]
        restarts = runner.Restarts(clock=lambda: now[0])
        assert restarts.is_due()
        now[0] += 1
        assert not restarts.is_due()
        now[0] += 1
        assert restarts.is_due()

        now[0] += 61

        assert restarts.is_due()
