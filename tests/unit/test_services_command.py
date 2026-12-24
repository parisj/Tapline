"""`pixi run services` with programs that only write down how they were called."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tools import services

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def programs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("PATH", str(tmp_path))
    return tmp_path


def install(directory: Path, name: str, *, has_compose: bool = True, code: int = 0) -> None:
    program = directory / name
    program.write_text(
        "#!/bin/sh\n"
        f'[ "$*" = "compose version" ] && exit {0 if has_compose else 1}\n'
        f'echo "{name} $*" >> {directory}/calls\n'
        f"exit {code}\n"
    )
    program.chmod(0o755)


def calls(directory: Path) -> list[str]:
    return (directory / "calls").read_text().splitlines()


def test_up_starts_and_waits_until_the_services_work(programs: Path) -> None:
    install(programs, "docker")

    assert services.main(["up"]) == 0

    [call] = calls(programs)
    assert call.startswith("docker compose -f ")
    assert call.endswith("compose.yaml up --detach --wait")


def test_a_profile_is_handed_on(programs: Path) -> None:
    install(programs, "docker")

    services.main(["up", "--profile", "observability"])

    assert calls(programs)[0].endswith("compose.yaml --profile observability up --detach --wait")


def test_down_also_stops_what_a_profile_started_and_keeps_the_data(programs: Path) -> None:
    install(programs, "docker")

    services.main(["down"])

    assert calls(programs)[0].endswith("compose.yaml --profile observability down")


@pytest.mark.parametrize("docker_without_compose", [True, False])
def test_podman_is_used_when_docker_cannot(programs: Path, docker_without_compose: bool) -> None:
    if docker_without_compose:
        install(programs, "docker", has_compose=False)
    install(programs, "podman")

    assert services.main(["up"]) == 0

    assert [call.split()[0] for call in calls(programs)] == ["podman"]


def test_without_either_it_says_what_is_missing(programs: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert services.main(["up"]) == 1

    assert "docker compose" in capsys.readouterr().err


def test_a_failure_of_compose_is_a_failure(programs: Path) -> None:
    install(programs, "docker", code=14)
    install(programs, "podman")

    assert services.main(["up"]) == 14
    assert [call.split()[0] for call in calls(programs)] == ["docker"]
