# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Dashboard

- New design, logo and colours, with a light and a dark theme that follow the system. Five pages instead of seven: Overview, Tasks, Metrics, Processors, System. Addresses of 0.1.0 still work
- Values that cannot be read are shown as unknown. Before, they were shown as 0, and every processor that had run showed 100 % success
- The state of Kafka, MinIO, Prometheus and the pipeline comes from asking each of them
- Task counts use counters the pipeline updates, include the first failure of a processor, and leave out history Prometheus did not see. The chart breaks where nothing was recorded
- A page says why something is unknown: storage away, server away, or a fault. Sections load on their own, so one slow service does not hold up the page
- Metrics stored by both writers are counted once; median, spread and 95th percentile are shown; positions, densities, categories and rates are drawn
- Plotly and all other third-party requests are gone; the page forbids inline script; stored files are downloaded, never opened as a page
- The dashboard starts without MinIO and connects when it appears. Wrong configuration stops it with an error
- Links to other services are set in `src/config/dashboard.toml`
- `pixi run demo` shows the dashboard with made-up data

### Workers and ingest

- A message that cannot be decoded, or a task with missing fields, is skipped, logged with its position and counted in `tapline_kafka_consume_errors_total`; it used to end the worker thread without a word
- Offsets are committed only for tasks whose events Kafka has confirmed, for every partition, after 10 messages (`commit_batch_size`) or 5 seconds; after a stop or a crash an unfinished task runs again
- The pipeline process shuts down and exits with an error when a worker thread dies, for example because Kafka did not take its events
- Publishing waits for room when the local Kafka queue is full instead of raising
- `EventConsumer.commit()` and `commit_offsets()` are replaced by `mark_processed()` and `commit_processed()`
- Events written before the rename from job to task (`JOB_CREATED` and so on) are read again instead of raising
- A processor that raises an exception without a message fails its task instead of completing it, and `TASK_FAILED` names the original exception type
- A task whose artifact cannot be stored fails instead of completing without it
- Two directories can use the same processor with different settings; the second one was never initialized
- `tapline_tasks_created_total` counts every published task per directory

### Aggregation, storage and configuration

- A window or a batch of Flink aggregates that cannot be stored is kept and written once storage is back; Kafka offsets are committed only after that. When 100,000 measurements wait, reading pauses instead of dropping data
- The last window is written when it ends, even if no further measurement arrives
- A restart no longer stores raw values twice, and the two parts of a minute with a restart in between no longer replace each other
- Percentiles and standard deviation match NumPy's `percentile` and `std(ddof=1)`; before, p95 of 1 to 100 was 96 and the deviation was too small for few values
- NaN and infinite values are left out of an aggregate and counted in `summary.non_finite_count`; before, one of them made the stored document invalid JSON
- Storing an object is repeated after a network error; a permanent error such as `AccessDenied` fails at once
- The aggregate sink exits with an error when its collector thread dies, so the pipeline runner restarts it
- The pipeline runner gives each process 35 seconds instead of 5 to store its last window on stop
- The aggregation, the collector of raw values and the consumer of Flink aggregates write to the bucket names set in `minio.toml`
- The collector of raw values and the consumer of Flink aggregates connect with the TLS and SASL settings of `kafka.toml`
- `KAFKA_BOOTSTRAP_SERVERS`, `KAFKA_SASL_USERNAME` and `KAFKA_SASL_PASSWORD` override `kafka.toml`; passwords no longer appear when the Kafka configuration is printed

### Development

- Rulebook for people and coding agents (`AGENTS.md`), with a brief for each role: orchestrator, planner, worker, reviewer, ask
- Requirements with acceptance criteria, a decision log, and `pixi run trace`, which fails when a criterion has neither a test nor an open task
- Browser and JavaScript tests for the interface (`pixi run -e ui test-ui`, `test-js`)
- `pixi run check` runs every check CI runs; CI also runs on stacked pull requests

## [0.1.0] - 2026-05-04

Initial public release under the **PolyForm Noncommercial 1.0.0** license.

### Pipeline core

- File ingestion via directory observer with deduplication and stability detection
- Kafka-backed event streaming (`tasks`, `metrics`, `results`, `audit` topics)
- Cooperative-sticky partition assignment to avoid stop-the-world rebalances
- Worker pool with batched offset commits, dedicated I/O thread pool, and parallel artifact uploads
- Per-worker `WORKERS_ACTIVE` gauge with `worker_id` label for accurate busy/idle accounting

### Processor framework

- Base `Processor` interface with `(name, version)` registry
- Built-in processors: analysis_probe, blob_detection, edge_detection, image_quality, histogram_analysis, contour_analysis
- Optional `model_inference` and `model_yolo_segmentation` (gated behind the `ml` pixi environment)
- `model_` prefix triggers slow-task partition pausing

### Metric system

- `Measurement` carries value plus `AggregationType` flags (`STATS`, `HISTOGRAM`, `OUTLIERS`, `TALLY`, `RATE`, `SCATTER_ELLIPSE`, `DENSITY_MAP`, `RAW`)
- Python-based time-windowed aggregation (Flink SQL path optional)
- `AnalyzerRegistry` enables lazy registration of new analyzers

### Storage and audit

- MinIO content-addressed storage with sharded keys (`bucket/ab/cd/{full_hash}`)
- `EventEnvelope` wrapped with hash chain for tamper-evident audit replay
- Configurable `SignatureProvider` interface (HMAC/PKI implementations to follow)

### Dashboard

- Flask + vanilla JS dashboard at `http://localhost:5007`
- Modular blueprints (`prometheus`, `kafka`, `metrics`, `artifacts`, `audit`)
- `ViewerRegistry` dispatches artifact previews by MIME type
- Rate-limiting middleware and security headers
- Hash-based deep linking to dashboard tabs

### Observability

- OpenTelemetry tracing with graceful degradation when no OTLP exporter is reachable
- Prometheus metrics for ingest, workers, and aggregation
- Structured JSON logging with correlation IDs

### CI / quality

- Ruff lint + format, mypy type-check, pytest with coverage
- Bandit static analysis and gitleaks secret scanning
- Codecov coverage reporting

### Documentation

- Self-contained `README.md` with screenshots and quick-start
- `docs/` directory holding `architecture.md`, `architecture-guide.html`, `development.md`, and `contributing.md`
- Local Inter + JetBrains Mono fonts (no CDN dependency)

### Known limitations

The following items are tracked for future releases and were surfaced by the
multi-agent review used for this release. They are intentionally documented
here rather than silently ignored.

- Pipeline runner crashes when `TAPLINE_USE_FLINK_SQL=true` (HIGH-1, backend report)
- Audit `publish_with_audit` dual-write is not atomic; failed audit writes are silent (HIGH-5)
- Hash chain content hash is keyless and therefore replayable by an attacker with storage write access (security M-3)
- Dashboard binds to `0.0.0.0` with no authentication; tighten before exposing beyond loopback (security H-4)
- Several dashboard `innerHTML` call sites still need defensive escaping (frontend C-1)
