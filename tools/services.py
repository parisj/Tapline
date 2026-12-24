"""Start and stop the services of `compose.yaml`, with Docker or with Podman.

pixi run services                            Kafka, SeaweedFS and Prometheus
pixi run services --profile observability    also Grafana
pixi run services-down                       stop them all, and keep their data
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

COMPOSE_FILE = Path(__file__).resolve().parent.parent / "compose.yaml"
PROFILES = ("observability",)
_ENGINES = ("docker", "podman")


def find_compose() -> list[str] | None:
    """The first of `docker compose` and `podman compose` that is installed. Docker can be there without its plugin."""
    for engine in _ENGINES:
        command = [engine, "compose"]
        try:
            found = subprocess.run([*command, "version"], capture_output=True, check=False)
        except OSError:
            continue
        if found.returncode == 0:
            return command
    return None


def main(arguments: list[str] | None = None) -> int:
    """Run compose and return its exit code."""
    parser = argparse.ArgumentParser(description="Start and stop the services Tapline needs")
    parser.add_argument("action", choices=("up", "down"))
    parser.add_argument("--profile", action="append", choices=PROFILES, default=[], help="start these services as well")
    options = parser.parse_args(arguments)

    compose = find_compose()
    if compose is None:
        sys.stderr.write("Neither `docker compose` nor `podman compose` works here. Install one of them.\n")
        return 1

    # Compose leaves the services of a profile running unless it is named
    profiles = options.profile if options.action == "up" else PROFILES
    action = ["up", "--detach", "--wait"] if options.action == "up" else ["down"]
    flags = [part for profile in profiles for part in ("--profile", profile)]
    return subprocess.run([*compose, "-f", str(COMPOSE_FILE), *flags, *action], check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
