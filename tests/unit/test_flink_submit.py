"""The SQL job is either proven to run, or proven not to. Nothing in between counts as running.

The cluster is a small HTTP server that answers like the REST interface of Flink. ``docker`` is a program in the path
that runs the command for the container here, with a stand-in for the SQL client.
"""

from __future__ import annotations

import json
import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

import pytest

from src.flink import submit
from src.flink.jobs import submit_job
from src.flink.submit import JOB_NAME, FlinkJobError, ensure_aggregation_job_running

if TYPE_CHECKING:
    from collections.abc import Iterator

SECRET = "hunter2\"\\'x"

# It does what the test says, and notes what it was given and who could read it.
CLIENT = """#!/bin/sh
[ "$1" = "-f" ] || exit 9
cat "$2" > "$NOTES/sql"
stat -c %a "$2" > "$NOTES/mode"
echo "$2" > "$NOTES/file"
cat "$2"  # The real one repeats the statements too.
. "$NOTES/behaviour"
"""
DOCKER = """#!/bin/sh
echo "$@" > "$NOTES/arguments"
[ -e "$NOTES/no-container" ] && { echo "No such container" >&2; exit 1; }
shift 3
exec "$@"
"""


class Cluster:
    """Answers like Flink. ``states`` are the states a new job goes through, one for every time someone looks."""

    def __init__(self) -> None:
        self.jobs: list[dict[str, object]] = []
        self.states = ["RUNNING"]
        self.cancels = True
        self.is_broken = False
        cluster = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self._answer(500 if cluster.is_broken else 200, {"jobs": cluster.look()})

            def do_POST(self) -> None:  # from the stand-in for the client
                name = self.rfile.read(int(self.headers["Content-Length"])).decode()
                cluster.start(name)
                self._answer(200, {})

            def do_PATCH(self) -> None:
                address = urlparse(self.path)
                assert parse_qs(address.query) == {"mode": ["cancel"]}
                for job in cluster.jobs:
                    if address.path == f"/jobs/{job['jid']}" and cluster.cancels:
                        job["states"] = ["CANCELED"]
                self._answer(202, {})

            def _answer(self, status: int, content: object) -> None:
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(content).encode())

            def log_message(self, *_arguments: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def start(self, name: str, states: list[str] | None = None) -> None:
        self.jobs.append({"jid": f"id{len(self.jobs)}", "name": name, "states": list(states or self.states)})

    def look(self) -> list[dict[str, object]]:
        shown = []
        for job in self.jobs:
            states = job["states"]
            assert isinstance(states, list)
            state = states.pop(0) if len(states) > 1 else states[0]
            state, _, running = state.partition(" ")
            tasks = {"total": 4, "running": int(running or (4 if state == "RUNNING" else 0))}
            shown.append({"jid": job["jid"], "name": job["name"], "state": state, "tasks": tasks})
        return shown

    def alive(self) -> list[object]:
        return [job["name"] for job in self.jobs if job["states"][-1] not in {"CANCELED", "FAILED"}]  # type: ignore[index]

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def cluster(monkeypatch: pytest.MonkeyPatch) -> Iterator[Cluster]:
    cluster = Cluster()
    monkeypatch.setenv("FLINK_REST_URL", cluster.url)
    monkeypatch.setattr(submit, "_LOOK_AGAIN_SEC", 0.01)
    monkeypatch.setattr(submit, "_START_SEC", 0.5)
    monkeypatch.setattr(submit, "_CANCEL_SEC", 2)
    yield cluster
    cluster.close()


@pytest.fixture
def notes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cluster: Cluster) -> Path:
    """Put docker and the client in place. The client submits the job, unless the file ``behaviour`` says otherwise."""
    for name, text in (("docker", DOCKER), ("bin/sql-client.sh", CLIENT)):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setenv("FLINK_HOME", str(tmp_path))
    monkeypatch.setenv("NOTES", str(tmp_path))
    (tmp_path / "behaviour").write_text(submits(cluster))
    return tmp_path


@pytest.fixture
def secured(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Let Kafka need a password."""
    text = Path("src/config/kafka.toml").read_text(encoding="utf-8")
    config = tmp_path / "kafka.toml"
    config.write_text(text.replace('protocol = "PLAINTEXT"', 'protocol = "SASL_PLAINTEXT"\nsasl_mechanism = "PLAIN"'))
    monkeypatch.setattr(submit, "_KAFKA", config)
    monkeypatch.setenv("KAFKA_SASL_USERNAME", "ada")
    monkeypatch.setenv("KAFKA_SASL_PASSWORD", SECRET)


def submits(cluster: Cluster, name: str = JOB_NAME) -> str:
    return f"curl -s -X POST --data '{name}' {cluster.url} > /dev/null\n"


class TestTheJobRuns:
    def test_it_is_submitted_and_seen_running(self, cluster: Cluster, notes: Path) -> None:
        cluster.states = ["INITIALIZING", "CREATED", "RUNNING 0", "RUNNING 3", "RUNNING"]

        assert ensure_aggregation_job_running() is True

        assert cluster.alive() == [JOB_NAME]
        assert f"SET 'pipeline.name' = '{JOB_NAME}';" in (notes / "sql").read_text()

    def test_one_that_runs_already_is_not_submitted_again(self, cluster: Cluster, notes: Path) -> None:
        cluster.start(JOB_NAME)

        assert ensure_aggregation_job_running() is True

        assert not (notes / "sql").exists()

    def test_the_job_of_someone_else_does_not_count(self, cluster: Cluster, notes: Path) -> None:
        cluster.start("their own job")

        assert ensure_aggregation_job_running() is True

        assert cluster.alive() == ["their own job", JOB_NAME]


class TestTheJobDoesNotRun:
    """Then nothing of it is left, so that the Python aggregation can take over all of the work."""

    def test_no_cluster(self, cluster: Cluster, notes: Path) -> None:
        cluster.close()

        assert ensure_aggregation_job_running() is False

    def test_a_cluster_that_answers_with_errors(self, cluster: Cluster, notes: Path) -> None:
        cluster.is_broken = True

        assert ensure_aggregation_job_running() is False
        assert not (notes / "sql").exists()

    def test_no_docker(self, cluster: Cluster, notes: Path) -> None:
        (notes / "docker").unlink()

        assert ensure_aggregation_job_running() is False

    def test_no_container(self, cluster: Cluster, notes: Path) -> None:
        (notes / "no-container").touch()

        assert ensure_aggregation_job_running() is False

    @pytest.mark.parametrize("code", [0, 1])
    def test_a_client_that_submits_nothing(self, cluster: Cluster, notes: Path, code: int) -> None:
        """Also when it says that it did, or ends without an error."""
        cluster.start("their own job")
        (notes / "behaviour").write_text(f"echo 'Job has been submitted'\nexit {code}\n")

        assert ensure_aggregation_job_running() is False
        assert cluster.alive() == ["their own job"]

    def test_a_client_that_does_not_end_is_stopped(
        self, cluster: Cluster, notes: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Stopped where it runs, otherwise it could submit the job later."""
        monkeypatch.setattr(submit, "_CLIENT_SEC", 1)
        (notes / "behaviour").write_text(f"sleep 3\n{submits(cluster)}")

        assert ensure_aggregation_job_running() is False
        assert not threading.Event().wait(2.5)
        assert cluster.jobs == []
        assert not Path((notes / "file").read_text().strip()).exists()

    @pytest.mark.parametrize(
        "states",
        [
            ["FAILED"],
            ["CREATED"],  # no room in the cluster
            ["RUNNING 3"],
            ["RUNNING", "RESTARTING"],
            ["RUNNING", "FAILED"],
            ["RUNNING", "RESTARTING", "RUNNING", "RESTARTING", "RUNNING", "RESTARTING"],  # cannot reach Kafka
        ],
    )
    def test_a_job_that_does_not_stay_up_is_cancelled(self, cluster: Cluster, notes: Path, states: list[str]) -> None:
        cluster.states = states

        assert ensure_aggregation_job_running() is False
        assert cluster.alive() == []

    def test_one_from_before_that_does_not_work_is_cancelled(self, cluster: Cluster, notes: Path) -> None:
        cluster.start(JOB_NAME, ["RESTARTING"])

        assert ensure_aggregation_job_running() is False
        assert cluster.alive() == []


class TestNobodyKnows:
    def test_a_job_that_cannot_be_cancelled_is_an_error(self, cluster: Cluster, notes: Path) -> None:
        cluster.states = ["RESTARTING"]
        cluster.cancels = False

        with pytest.raises(FlinkJobError, match="could not be cancelled"):
            ensure_aggregation_job_running()

    def test_a_cluster_that_goes_away_after_the_job_was_submitted_is_an_error(
        self, cluster: Cluster, notes: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        submit_sql = submit._submit

        def submit_and_go(sql: str) -> bool:
            is_done = submit_sql(sql)
            cluster.is_broken = True
            return is_done

        monkeypatch.setattr(submit, "_submit", submit_and_go)

        with pytest.raises(FlinkJobError, match="does not say"):
            ensure_aggregation_job_running()

    def test_a_docker_that_hangs_is_an_error(
        self, cluster: Cluster, notes: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(submit, "_CLIENT_SEC", 0)
        monkeypatch.setattr(submit, "_DOCKER_SEC", 0.3)
        (notes / "docker").write_text("#!/bin/sh\nexec sleep 5\n")

        with pytest.raises(FlinkJobError, match="docker did not answer"):
            ensure_aggregation_job_running()


@pytest.mark.usefixtures("secured")
class TestPasswords:
    def test_the_job_gets_it_and_nobody_else_can_read_it(
        self, cluster: Cluster, notes: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level("DEBUG")

        assert ensure_aggregation_job_running() is True

        assert "hunter2" in (notes / "sql").read_text()
        assert (notes / "mode").read_text() == "600\n"
        assert not Path((notes / "file").read_text().strip()).exists()
        assert "hunter2" not in (notes / "arguments").read_text()
        assert "hunter2" not in caplog.text

    def test_it_is_in_no_log_when_the_client_repeats_it_with_an_error(
        self, cluster: Cluster, notes: Path, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
    ) -> None:
        caplog.set_level("DEBUG")
        said = "[ERROR] org.apache.flink.table.api.ValidationException: near 'hunt"
        (notes / "behaviour").write_text(f'echo "{said}"\ncat "$2" >&2\nexit 1\n')

        assert ensure_aggregation_job_running() is False

        assert "ValidationException" in caplog.text
        assert "hunt" not in caplog.text + "".join(capfd.readouterr())

    def test_settings_flink_cannot_use_are_named_before_anything_is_submitted(
        self, cluster: Cluster, notes: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("KAFKA_SASL_PASSWORD")

        assert ensure_aggregation_job_running() is False

        assert "KAFKA_SASL_PASSWORD" in caplog.text
        assert not (notes / "sql").exists()


def test_without_a_password_the_reason_is_in_the_log(
    cluster: Cluster, notes: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (notes / "behaviour").write_text("echo '[ERROR] Could not find any factory for identifier kafka'\nexit 1\n")

    assert ensure_aggregation_job_running() is False

    assert "Could not find any factory for identifier kafka" in caplog.text


class TestCommand:
    """``pixi run run-flink-job``"""

    def test_it_ends_without_an_error_only_when_the_job_runs(self, cluster: Cluster, notes: Path) -> None:
        submit_job.main()

        cluster.jobs.clear()
        cluster.states = ["FAILED"]
        with pytest.raises(SystemExit) as ended:
            submit_job.main()
        assert ended.value.code == 1

        cluster.states = ["RESTARTING"]
        cluster.cancels = False
        with pytest.raises(SystemExit) as ended:
            submit_job.main()
        assert ended.value.code == 1


def test_the_stand_in_is_a_program(notes: Path) -> None:
    assert (notes / "docker").stat().st_mode & stat.S_IXUSR


@pytest.mark.parametrize("job", [{"state": "RUNNING"}, {"state": "RUNNING", "tasks": {"total": 0, "running": 0}}])
def test_a_job_without_tasks_is_not_up(job: dict[str, Any]) -> None:
    assert not submit._is_up(job)
