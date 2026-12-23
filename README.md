<div align="center">

<img src="src/visualization/static/favicon.svg" alt="" width="72">

# Tapline

**Configuration-driven evaluation pipeline for continuous data ingestion, processing, and time-windowed analysis.**

[![CI](https://github.com/parisj/Tapline/actions/workflows/tests.yml/badge.svg)](https://github.com/parisj/Tapline/actions/workflows/tests.yml)
[![Coverage](https://codecov.io/gh/parisj/Tapline/branch/master/graph/badge.svg)](https://codecov.io/gh/parisj/Tapline)
[![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![License](https://img.shields.io/badge/license-PolyForm--NC%201.0.0-00D4AA)](LICENSE)

<sub>Ingest -> Kafka -> Workers -> Processors -> MinIO -> Aggregation -> Dashboard</sub>

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/overview-dark.png">
  <img src="docs/screenshots/overview.png" alt="Tapline overview: completed and failed tasks, success rate, duration and tasks per minute" width="900">
</picture>

</div>

---

> Tapline was developed in a private repository and made public after the initial framework reached stability. Full history: [PR #1](https://github.com/parisj/Tapline/pull/1).

## What is Tapline

Tapline is an opinionated framework for building **streaming evaluation pipelines** that
behave the same in development and production:

- **File ingest** is a directory observer that waits until a file is stable and skips files it has seen
- **Routing** is one TOML table per directory, mapping files to a `(processor, version, settings)` tuple
- **Execution** is a Kafka-backed worker pool with cooperative-sticky partition assignment, batched offset commits, and parallel artifact uploads
- **Storage** is content-addressed MinIO with sharded keys (`bucket/ab/cd/<hash>`)
- **Aggregation** turns measurements into time-windowed summaries via a Python pipeline (Flink SQL is optional)
- **Audit** links the task events of each source with SHA-256 hashes. It is not yet proof against tampering: see `REQ-AUDIT-1` in the [requirements](docs/requirements.md)
- **Dashboard** shows tasks, metrics, processors and the state of every service, and says so when it does not know

The framework makes no assumption about what your processors do. The included
examples (`analysis_probe`, `blob_detection`, `edge_detection`, `image_quality`,
`histogram_analysis`, `contour_analysis`) are illustrative; the pipeline itself
is domain-agnostic.

## Dashboard

Five pages, one question each. Light and dark, phone and desktop, no third-party requests. Every filter and every open
file has its own address. How it is designed: [docs/design-system.md](docs/design-system.md).

<table>
<tr>
<td width="50%"><img src="docs/screenshots/task.png" alt="A task with its files"></td>
<td width="50%"><img src="docs/screenshots/metric.png" alt="One metric with its distribution"></td>
</tr>
<tr>
<td align="center"><sub>Tasks: what a task produced</sub></td>
<td align="center"><sub>Metrics: what the processors measured</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/processors.png" alt="Processors with their results"></td>
<td width="50%"><img src="docs/screenshots/system.png" alt="State of the services and the storage"></td>
</tr>
<tr>
<td align="center"><sub>Processors: which one watches what, and how well it works</sub></td>
<td align="center"><sub>System: whether everything it depends on works</sub></td>
</tr>
</table>

## Quick start

See the dashboard with made-up data, without any services:

```bash
pixi run demo                 # http://localhost:5007
```

The full pipeline needs Kafka, MinIO and Prometheus. The repository does not contain a complete compose file yet
(open task `compose-stack`), so step 3 assumes your own.

```bash
# 1. Install dependencies (pixi resolves the conda + pypi env)
pixi install

# 2. Provide environment overrides
cp .env.example .env

# 3. Bring up Kafka, MinIO, Flink, Prometheus, Jaeger, Grafana, Loki
docker-compose up -d

# 4. Run the full pipeline (ingest + workers + aggregation)
pixi run pipeline

# 5. Open the dashboard in another shell
pixi run dashboard            # http://localhost:5007
```

Drop files into one of the `paths_test/path0..path7` directories and they will
flow through the pipeline within a few seconds.

## Core concepts

| Concept | Where it lives | What it does |
|---|---|---|
| `Task` | `src/domain/tasks.py` | Unit of work: file path + metadata + lifecycle state |
| `Processor` | `src/algorithms/base.py` | One-time `initialize()`, per-task `run() -> ProcessorResult` |
| `Measurement` | `src/domain/results.py` | A value plus an `AggregationType` bitmask |
| `AggregationType` | `src/domain/evaluation.py` | `STATS`, `HISTOGRAM`, `OUTLIERS`, `TALLY`, `RATE`, `SCATTER_ELLIPSE`, `DENSITY_MAP`, `RAW` |
| `Analyzer` | `src/evaluation/analyzers/base.py` | Transforms grouped measurements into summaries and artifacts |
| `EventEnvelope` | `src/domain/events.py` | Immutable event with `content_hash` / `prev_hash` chain |
| `ArtifactRef` | `src/storage/models.py` | `bucket/ab/cd/<full_hash>` reference handed back from MinIO |

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| Runtime | Python 3.12 (pinned) | PyFlink + grpcio compatibility |
| Package manager | Pixi | Conda + PyPI in a single lockfile |
| Streaming | Kafka via confluent-kafka 2.3+ | Cooperative-sticky assignment, batch commits |
| Aggregation | Python window aggregator (default) or Flink SQL | Default keeps the dependency surface small |
| Object store | MinIO | S3 API, content-addressed keys |
| Observability | OpenTelemetry, Prometheus, Loki, Jaeger | Plug-and-play through docker-compose |
| Dashboard | Flask + ES modules + SVG | No build step, no third-party requests |
| Tests | pytest, Node test runner, Playwright | Unit, interface in a real browser, integration, e2e |
| Lint / type | ruff + mypy | Single source of style |

## Adding a processor

```python
class ScoreProcessor(Processor):
    @property
    def name(self) -> str:
        return "score_processor"

    @property
    def version(self) -> str:
        return "1.0.0"

    def run(self, image_bytes: bytes, settings: Mapping[str, Any]) -> ProcessorResult:
        return ProcessorResult(
            metrics={"score": Measurement(0.87, AggregationType.STATS | AggregationType.HISTOGRAM)},
            artifacts={},
        )
```

1. Drop the class under `src/algorithms/`
2. Register it in `src/algorithms/registry.py`
3. Add a `[route.pathN]` entry in `src/config/routes.toml`
4. Drop a settings TOML in `src/config/algorithms/`

Kafka topics, MinIO buckets, dashboard rendering, and aggregation are wired automatically.

## Commands

```bash
# Pipeline
pixi run pipeline              # Full pipeline (ingest + workers + aggregation)
pixi run run                   # Main pipeline only
pixi run dashboard             # Web dashboard at http://localhost:5007
pixi run demo                  # The same with made-up data
pixi run aggregate-sink        # Standalone metric-values collector
pixi run run-flink-agg         # Standalone Python aggregation

# Quality
pixi run check                 # Lint, format, types, trace, unit tests, bandit
pixi run -e ui test-js         # Interface logic
pixi run -e ui test-ui         # Interface in a browser
pixi run trace                 # Requirements against tests
```

## Service map

| Service | Port | URL |
|---|---|---|
| Dashboard | 5007 | http://localhost:5007 |
| MinIO Console | 9001 | http://localhost:9001 |
| Grafana | 3000 | http://localhost:3000 |
| Prometheus | 9091 | http://localhost:9091 |
| Jaeger | 16686 | http://localhost:16686 |
| Flink Job Manager | 8081 | http://localhost:8081 |

## Performance and security knobs

`src/config/pipeline.toml`:

```toml
[workers]
max_workers = "auto"           # cpu_count // auto_divisor, clamped by min_workers
commit_batch_size = 10         # Batched offset commits reduce per-message latency
io_workers = 4                 # File reads on a dedicated thread pool
artifact_upload_workers = 4    # Concurrent MinIO uploads per task
```

`src/config/kafka.toml` exposes TLS/SASL via the `[security]` table.
`KAFKA_BOOTSTRAP_SERVERS`, `KAFKA_SASL_USERNAME` and `KAFKA_SASL_PASSWORD` in
the environment win over the file; keep the credentials there.

`src/config/minio.toml` defaults to `secure = false` for local development -
flip it to `true` (and set the matching CA bundle) before exposing MinIO
beyond loopback.

## Documentation

| Topic | File |
|---|---|
| Architecture overview | [docs/architecture.md](docs/architecture.md) |
| Architecture guide (HTML) | [docs/architecture-guide.html](docs/architecture-guide.html) |
| Development setup | [docs/development.md](docs/development.md) |
| Requirements and open work | [docs/requirements.md](docs/requirements.md) |
| Decisions | [docs/decisions.md](docs/decisions.md) |
| Design system | [docs/design-system.md](docs/design-system.md) |
| Contributing | [docs/contributing.md](docs/contributing.md), [AGENTS.md](AGENTS.md) |
| Release history | [CHANGELOG.md](CHANGELOG.md) |

## License

Tapline is released under the [PolyForm Noncommercial License 1.0.0](LICENSE).

In short: you may use, modify, and redistribute the code for any
**noncommercial** purpose - personal projects, research, education, and
nonprofit work. **Commercial use is not permitted** under this license.
For commercial licensing, contact the maintainer.
