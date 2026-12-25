# Development

Linux, Git and [pixi](https://pixi.sh) are enough. Pixi installs Python 3.12 and every package in the locked version.

```bash
git clone https://github.com/parisj/Tapline.git
cd Tapline
pixi run check
```

## Commands

| Command | Does |
|---|---|
| `pixi run demo` | The dashboard with made-up files of many kinds in 48 folders. `--large` has more than a thousand at 24 places and takes a minute to begin, `--small` has five with pictures, `--state empty` and `--state down` show the other cases |
| `pixi run check` | Lint, format, types, unit tests and security check, as in CI |
| `pixi run test-unit` | Unit tests only, no services needed |
| `pixi run -e ui test-js` | Logic of the page |
| `pixi run -e ui test-ui` | The page in a browser. Once before: `pixi run -e ui playwright install chromium-headless-shell` |
| `pixi run check-setup` | Whether the settings are right |
| `pixi run format` | Format the code |
| `pixi run precommit-install` | Run the checks before every commit |

The tests in `tests/integration` and `tests/e2e` need Kafka, the storage and the dashboard, and are skipped when these do not
run. In CI a skipped one is a failure. To run them like CI, with a filled `.env`:

```bash
pixi run services
set -a; . ./.env; set +a        # the tests take the keys of the storage from the environment
pixi run dashboard &
pixi run test-services
```

`pixi run test-ui` also plays through the alerts, when `promtool` of [Prometheus](https://prometheus.io) is installed.

## Where things are

| Directory | Holds |
|---|---|
| `src/domain` | Tasks, events, measurements. Imports nothing from the others |
| `src/clients` | Files from other devices, over SSH |
| `src/ingest`, `src/dispatch` | From a file to a task with a processor |
| `src/streaming`, `src/workers` | Kafka, and the pool that runs the processors |
| `src/algorithms` | The processors |
| `src/app` | The processes, aggregation and collector |
| `src/setup` | Checks and changes the settings, and the commands that add folders and processors |
| `src/access` | Users, sessions and the log |
| `src/storage`, `src/config`, `src/observability` | Storage, settings, metrics, traces and logs |
| `src/visualization` | Server of the dashboard, with the page in `static/` |
| `tools` | The demo, and the command that starts the services |
| `compose.yaml`, `observability` | The services, with the alerts and the dashboard for Grafana |
| `tests` | Same layout, plus `js` and `ui` for the page |

## Tests

A change comes with a test that fails without it. Test behaviour through public functions, with expected values worked
out by hand. Replace only what crosses the process: Kafka, the storage, HTTP and the clock. `tests/unit/kafka_doubles.py` has
stand-ins for Kafka, and `tools/demo.py` for the services behind the dashboard.

## Contributing

Fixes, tests for edge cases and new processors are welcome. For anything larger, open an issue first. Branch from
`master`, run `pixi run check` and, after a change of the page, the interface tests. In the pull request, say what is
different for the user and how you checked it. New dependencies need a reason. Never commit passwords or keys.

Found a security problem? Report it privately, see [SECURITY.md](../SECURITY.md).
