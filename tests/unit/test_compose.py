"""What `compose.yaml` promises: the services of the quick start, closed to the network and without known passwords."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest
import yaml

COMPOSE = yaml.safe_load(Path("compose.yaml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]
PROMETHEUS = yaml.safe_load(Path("observability/prometheus.yml").read_text(encoding="utf-8"))

each_service = pytest.mark.parametrize("name", sorted(SERVICES))


def test_the_services_of_the_quick_start_start_without_a_profile() -> None:
    assert {name for name, service in SERVICES.items() if "profiles" not in service} == {
        "kafka",
        "prometheus",
        "seaweedfs",
    }
    assert SERVICES["grafana"]["profiles"] == ["observability"]


@each_service
def test_an_image_is_pinned_by_registry_tag_and_digest(name: str) -> None:
    assert re.fullmatch(r"docker\.io/[\w/-]+:[\w.-]*\d[\w.-]*@sha256:[0-9a-f]{64}", SERVICES[name]["image"])


@each_service
def test_a_service_says_whether_it_works(name: str) -> None:
    # Not CMD-SHELL: podman-compose hands that on as a list of one, which Podman may take for the name of a program
    assert SERVICES[name]["healthcheck"]["test"][0] == "CMD"


@each_service
def test_data_is_in_a_named_volume(name: str) -> None:
    named = [volume.split(":")[0] for volume in SERVICES[name]["volumes"] if not volume.startswith("./")]

    assert named
    assert set(named) <= set(COMPOSE["volumes"])


def listens_on(service: dict) -> list[str]:
    """The addresses of the host a service can be reached at."""
    if service.get("network_mode") != "host":
        return [port.rsplit(":", 2)[0] for port in service["ports"]]
    flags = [part.removeprefix("--web.listen-address=") for part in service.get("command", []) if "listen" in part]
    return [flag.rsplit(":", 1)[0] for flag in flags] or [service["environment"]["GF_SERVER_HTTP_ADDR"]]


@each_service
def test_only_this_machine_reaches_a_service(name: str) -> None:
    assert set(listens_on(SERVICES[name])) == {"127.0.0.1"}


def flags_of_the_storage() -> dict[str, str]:
    [script] = SERVICES["seaweedfs"]["command"]
    return dict(re.findall(r"(?<!\S)-([\w.]+)(?:=(\S+))?", script.partition("exec ")[2]))


def test_only_the_s3_port_of_the_storage_can_be_reached() -> None:
    """Its other parts, master, volume and filer, ask nobody for a password and would hand out every file."""
    flags = flags_of_the_storage()

    assert SERVICES["seaweedfs"]["ports"] == [f"127.0.0.1:9000:{flags['s3.port']}"]
    assert "network_mode" not in SERVICES["seaweedfs"]
    assert "expose" not in SERVICES["seaweedfs"]
    # Without these, other containers and every user of this machine reach them at the address of the container
    assert flags["ip.bind"] == flags["ip"] == "127.0.0.1"
    assert {name for name, value in flags.items() if value == "0.0.0.0"} == {"s3.ip.bind"}  # noqa: S104  in a container
    assert flags["s3.port.iceberg"] == flags["s3.port.lance"] == "0"


def test_the_storage_sends_nothing_to_its_makers() -> None:
    assert flags_of_the_storage()["master.telemetry"] == "false"


def test_the_storage_counts_as_healthy_only_when_it_writes_to_disk_before_it_confirms() -> None:
    [script] = SERVICES["seaweedfs"]["command"]
    configured = re.search(r"fs\.configure -locationPrefix=/buckets/ -fsync -apply.*touch (\S+)\)", script, re.DOTALL)

    assert configured
    assert configured[1] in SERVICES["seaweedfs"]["healthcheck"]["test"][-1]


def test_the_keys_of_the_storage_are_not_in_the_list_of_processes() -> None:
    assert "KEY" not in str(SERVICES["seaweedfs"]["command"])


def test_passwords_come_from_env_and_have_no_default() -> None:
    example = dict(
        line.split("=", 1) for line in Path(".env.example").read_text(encoding="utf-8").splitlines() if "=" in line
    )
    secrets = {
        value
        for service in SERVICES.values()
        for name, value in service.get("environment", {}).items()
        if re.search("USER$|PASSWORD$|KEY", name) and value != "admin"
    }

    assert len(secrets) == 3
    for value in secrets:
        required = re.fullmatch(r"\$\{(\w+):\?[^}]*\.env[^}]*\}", value)
        assert required, f"{value} does not stop compose with a hint when it is missing"
        assert example[required[1]] == ""


def test_prometheus_reads_the_ports_the_processes_open() -> None:
    port = tomllib.loads(Path("src/config/observability.toml").read_text(encoding="utf-8"))["metrics"]["port"]
    targets = [
        target for job in PROMETHEUS["scrape_configs"] for part in job["static_configs"] for target in part["targets"]
    ]

    # 8001 is fixed in src/app/flink_aggregation.py
    assert targets == [f"127.0.0.1:{port}", "127.0.0.1:8001"]
