# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Control center and signals

- The dashboard opens with the *Control center*. What is irregular is said completely: how much, compared with what, since when, and how the other places do, with a chart that has a scale, a unit and the usual range. Beside it stand all signals that are as usual, and how much work is done now and was before. What has one cause is one entry
- **A value that leaves its usual range is a problem, like a file that fails or does not come.** What is usual is learned from the last 24 hours, for every number in every folder
- New area *Signals*: every signal as a large chart, and a page for each with its course, all places on one scale, a file that shows what happened, and what changed. Pointing at a place draws its line in the chart, and pointing at a chart reads it
- The navigation has four areas and the settings. On a phone they are at the bottom, every level leads back to the one above, and the settings are behind a button on the control center
- The logo is a circle, and its two halves share a stroke where they meet
- New design: black or paper, three sizes of text, blue for what is measured, and one red for what is irregular and for nothing else
- The control center and the page of a signal fit on one screen, with 5 folders or 2,000
- When the storage cannot be read while something else is irregular, the control center says that the measurements are unknown, instead of "Signals 0"
- `pixi run demo --large` shows it with more than 1,000 folders at 24 places
- A processor names the measurement that stands for it (`leading`), and the unit of a measurement is shown
- **`tapline_tasks_completed_total` and `tapline_tasks_failed_total` have the new label `directory_key`.** Sum over it where a query names labels
- **Events and stored windows of measurements say which folder they came from** (`directory_key`, and `folders` in the documents of `aggregates`). Nothing that is stored has to be changed. Windows from before have no folders, and the Flink job does not write them yet

### Documents

- A film of 91 seconds shows what Tapline is for, from the systems that write files to who may change what. README, screenshots and all documents describe the new dashboard

### Any kind of file

- A processor says which files it reads: `files = (".csv",)`, or `("*",)` for every file. A folder can name others in `routes.toml`
- Tables, texts and sound have a preview, wherever a file is listed and where it is open. A failure that names a row or a line marks it
- Four new processors: `table_check`, `log_scan`, `vibration` and `sound_level`
- **`ingest.allowed_image_exts` is now `ingest.endings`.** The former name still works. The first parameter of `run` is `data`; processors that call it `image_bytes` keep working

### Folders and other devices

- Folders can be added and left on the page *Pipeline*, not only on the command line
- A folder can be on another device, a client: given by its IP address, a user and the path there. New files are copied over SSH and processed like all others. Nothing has to be installed on the device, and Tapline can only read there
- `pixi run add-client`, `watch-folder --client`, `src/config/clients.toml`, and the metric `tapline_client_up`

### Claude

- Claude can look at the pipeline, try settings and code on files, change settings, add folders, and create and change processors, over the Model Context Protocol at `/mcp`
- Access keys, created under *Account*. A key never allows more than its owner may do, ends by itself, and can be removed
- New role `developer`. Writing code is off unless `DASHBOARD_ALLOW_CODE=true` is set where the dashboard runs

### Layout

- The sign-in is a page of its own
- All pages with settings have the same structure: what it is on the left, the content on the right
- A processor has the tabs *Results*, *Settings* and *Code*. *Try it* compares other settings on the newest files before they are saved
- The log is grouped by day and shows changed lines of code

### Services

- `pixi run services` starts Kafka, SeaweedFS and Prometheus with Docker or Podman, and Grafana on request
- **SeaweedFS is the storage Tapline ships with**, because MinIO is not maintained any more. An existing MinIO keeps working, and [Operations](docs/operations.md#storage) says how to move
- One Grafana dashboard with metrics that exist, and alerts for Prometheus. The files for Loki, Promtail and Jaeger are gone, and so are metrics that never counted anything
- When the pipeline crashes, the runner shows its last output and ends with an error. The aggregation and the collector are started again after pauses that get longer
- Tracing is off until something receives the traces
- `SECURITY.md` says how to report a problem. CI runs the integration and end-to-end tests against real services

### Security

- New page *Security*: whether stored files, the history of events and the log of changes are still what was written, checked by their SHA-256 hashes. The same at `GET /api/integrity`, and for Claude as `check_integrity`
- The events of all tasks are kept in the new bucket `audit`, linked by hashes, so that a changed or missing one is noticed. **Create the bucket if the key of Tapline may not, and let no lifecycle rule delete from it**
- The log of changes is linked in the same way. Entries from before are counted as not covered. **`dashboard.db` is upgraded, and earlier versions cannot open it any more**
- Looking at the dashboard needs a sign-in once others can reach it: on another address than this machine, or behind a proxy. `[access] reading` in `dashboard.toml` changes that
- The dashboard runs on waitress, a server made for production

### Files and tasks

- A file is processed once per folder and content, also after a restart. **The first start after the update processes everything that is still in the folders once more.** A second file with the same content in the same folder is not processed
- `pixi run reprocess <folder key>` processes a folder again
- Files are found faster: 1,000 are published in under 5 seconds
- The files of one folder are shared by all workers. Missing topics are created with the partitions in `kafka.toml`, existing ones are not changed
- A task can take longer than 5 minutes and runs once
- A worker reads only files inside the folder of the task, with the content they were found with

### Speed

- The included processors measure the same with less work, and OpenCV no longer starts more threads than a worker has cores. The same images take about a third less processor time
- Watching large folders costs less while nothing arrives: with 20,000 files 15 % of a core instead of 56 %. A new file is found by its name with every look, within 0.2 s instead of 1.3 s. In such folders it can take a few seconds, half a minute at most, until a file whose **content was replaced under the same name** is noticed
- An open page reads again only what is new. Pages are sent compressed, and all parts of the dashboard load at the same time
- The first start no longer stops one of the processes when two of them create the same bucket

### Metrics and storage

- A measurement counts in the minute in which it was taken, also after an outage. How long a window waits for late ones: `windows.allowed_lateness_sec`
- A crash or a move between processes no longer loses or doubles measurements when several windows are open
- Metrics are stored under readable keys, and a page reads only what it shows: with 20,000 documents the last hour takes under a second instead of 20
- **Metrics stored by earlier versions are shown again after `pixi run migrate-storage`**
- The storage can delete old objects: number of days per bucket in the new section `[retention]` of `minio.toml`. Everything is kept unless you change it. The section `[lifecycle]`, which was never applied, still has no effect

### Processors

- The included processors measured some images wrongly, and are corrected: the direction and number of edges, peaks in a histogram, dark objects on a light ground, noise, and the coverage of YOLO. **Raise `version` in your `routes.toml` as in the shipped one, and check `max_noise`, whose default is now 0.1**
- A file that is no image fails. Before, it was counted with the value 0. What an image does not have, such as the size of a blob when there is none, is left out
- Settings that contradict each other are refused, at the start and in the dashboard

### Settings without effect

- Removed from the shipped files, and ignored in yours: `queue_maxsize`, `max_wait_sec` and `[evaluation]` in `pipeline.toml`, `max_object_size` in `minio.toml`, `[schema_registry]` in `kafka.toml`, and all of `flink.toml` but the length and lateness of a window, the consumer group and the address of Kafka
- The packages `src.evaluation` and `src.query` and the PyFlink jobs, which nothing used, are gone

### Flink (experimental)

- Flink aggregates completely or not at all: when its job does not run, the pipeline changes to its own aggregation, and it stops when nobody can say
- The job takes topics, window and security from the configuration. `pixi run run-flink-job` ends with an error unless the job runs

### Editing, users and the log

- Settings of processors and of the pipeline can be changed in the dashboard, with a sign-in. Comments in the files stay, wrong values are refused, and nobody overwrites someone else's change
- Users with roles: `viewer`, `editor`, `developer` and `admin`. Administrators manage them in the dashboard; `pixi run user` creates the first one. There is no default password
- A log of every change: who, when, old and new value, and why. Changes made directly in the files are noticed and logged, and so are users and sign-ins
- New: `TAPLINE_DATA_DIR`, `DASHBOARD_BEHIND_PROXY`. **Back up the directory `data`**
- Removed: `POST /api/cache/clear`, which anybody could call and the page did not use, and the benchmarks, which no longer ran

### Setup

- The page *Pipeline* shows folders, processors and the settings of the pipeline, and whether the running pipeline uses the files as they are now
- Every processor has a page with its results and its settings: value, default and meaning
- Processors declare their settings (`src/algorithms/settings.py`). A misspelled name, a wrong type or a value outside of the limits stops the start of the pipeline, with the file and the setting. Before, it had no effect and nobody said so
- `pixi run check-setup`, `pixi run watch-folder` and `pixi run new-processor`
- The settings files of `analysis_probe` and `model_inference` contained names these processors never read. They have files with their real settings now
- The shipped configuration watches `input/<processor>` instead of `paths_test/path0` to `path7`, with the five processors that work without further packages. `analysis_probe`, `model_inference` and `model_yolo_segmentation` are added with `watch-folder`. **If you use the shipped files, move your folders or change `[directories]`**
- `model_yolo_segmentation` reads `min_detection_count` below `[algorithm]` only, no longer below `[processor]`
- A folder without a route stops the start of the pipeline. Before, each of its files failed

### Dashboard

- New design and logo, with a light and a dark theme that follow the system. Numbers are drawn with their range over time, positions as a map, categories with their shares. A file shows everything it produced at once. Addresses of 0.1.0 still work
- Values that cannot be read are shown as unknown. Before, they were shown as 0, and every processor that had run showed 100 % success
- The state of Kafka, MinIO, Prometheus and the pipeline comes from asking each of them
- Task counts use counters the pipeline updates, include the first failure of a processor, and leave out history Prometheus did not see. The bars add up to the figures. The chart breaks where nothing was recorded
- A page says why something is unknown: storage away, server away, or a fault. Sections load on their own, so one slow service does not hold up the page
- Metrics stored by both writers are counted once; median, spread and 95th percentile are shown; positions, densities, categories and rates are drawn
- Plotly and all other third-party requests are gone; the page forbids inline script; stored files are downloaded, never opened as a page
- The dashboard starts without MinIO and connects when it appears. Wrong configuration stops it with an error
- The dashboard serves only the local machine unless `DASHBOARD_HOST` is set. Before, it listened on every network interface without a sign-in
- `PROMETHEUS_URL` sets the address of Prometheus, which was fixed to `http://localhost:9091`
- Links to other services are set in `src/config/dashboard.toml`
- `pixi run demo` shows the dashboard with made-up data

### Removed from the dashboard's interface

- `/api/prometheus/*`, which let anyone who reached the dashboard send any query to Prometheus
- `/api/kafka/*`, `/api/jaeger/services`, `/api/pipeline/status` and `/api/audit/stats`. The page did not use them, and they reported 0 or "stopped" when they did not know. `/api/status` says how each service is
- Previews of NPZ files, and the parameter `aggregation_mask`. A small packed file could use up the memory of the server. The files can still be downloaded

### Workers and ingest

- A file that vanishes or cannot be read while it is looked at no longer ends the search for new files. It is left out and tried again
- A file counts as seen only when Kafka has confirmed its task; before, a refused one was skipped for an hour
- The pipeline process exits with an error when the search for new files dies; before, it kept running without finding any
- A message that cannot be decoded, or a task with missing fields, is skipped, logged with its position and counted in `tapline_kafka_consume_errors_total`; it used to end the worker thread without a word
- Offsets are committed only for tasks whose events Kafka has confirmed, for every partition, after 10 messages (`commit_batch_size`) or 5 seconds; after a stop or a crash an unfinished task runs again
- The pipeline process shuts down and exits with an error when a worker thread dies, for example because Kafka did not take its events
- Publishing waits for room when the local Kafka queue is full instead of raising
- `EventConsumer.commit()` and `commit_offsets()` are replaced by `mark_processed()` and `commit_processed()`
- Events written before the rename from job to task (`JOB_CREATED` and so on) are read again instead of raising
- A processor that raises an exception without a message fails its task instead of completing it, and `TASK_FAILED` names the original exception type
- A processor that raises a very long error text, or `asyncio.CancelledError`, fails its task instead of ending the worker again after every restart
- A task whose artifact cannot be stored fails instead of completing without it
- Two directories can use the same processor with different settings; the second one was never initialized
- `tapline_tasks_created_total` counts every published task per directory

### Aggregation, storage and configuration

- A window or a batch of Flink aggregates that cannot be stored is kept and written once storage is back; Kafka offsets are committed only after that. When 100,000 measurements wait, reading pauses instead of dropping data
- The last window is written when it ends, even if no further measurement arrives
- A restart no longer stores raw values twice, and the two parts of a minute with a restart in between no longer replace each other
- Percentiles and standard deviation match NumPy's `percentile` and `std(ddof=1)`; before, p95 of 1 to 100 was 96 and the deviation was too small for few values
- NaN and infinite values are left out of an aggregate and counted in `summary.non_finite_count`; before, one of them made the stored document invalid JSON
- Storing an object, including the check whether it exists, is repeated after a network error; a permanent error such as `AccessDenied` fails at once, and no new attempt starts after 45 seconds
- The aggregate sink exits with an error when its collector thread dies, so the pipeline runner restarts it
- The pipeline runner stops all processes at the same time and gives them 35 seconds instead of 5 to store their last window. It reads their output meanwhile, so a process with much output no longer blocks and gets killed
- A process ends 28 seconds after it was asked to stop at the latest, also when Kafka is away or MinIO does not answer; a commit gives up after 5 seconds without an answer instead of 30 or more
- A rebalance or a lost partition during a storage outage no longer loses measurements; each stored window is committed on its own. A measurement is stored twice only when Kafka does not take the commit of a stored window
- The aggregation, the collector of raw values and the consumer of Flink aggregates write to the bucket names set in `minio.toml`
- The collector of raw values and the consumer of Flink aggregates connect with the TLS and SASL settings of `kafka.toml`
- `KAFKA_BOOTSTRAP_SERVERS`, `KAFKA_SASL_USERNAME` and `KAFKA_SASL_PASSWORD` override `kafka.toml`; passwords no longer appear when the Kafka or MinIO configuration is printed

### Documentation and development

- New README and documentation: architecture, processors, operations, development, design. The example processor, the commands and the links in the README are tested. The old HTML pages are gone
- Browser and JavaScript tests for the interface (`pixi run -e ui test-ui`, `test-js`), and `pixi run check` for everything CI runs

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
review of this release. They are intentionally documented
here rather than silently ignored.

- Pipeline runner crashes when `TAPLINE_USE_FLINK_SQL=true` (HIGH-1, backend report)
- Audit `publish_with_audit` dual-write is not atomic; failed audit writes are silent (HIGH-5)
- Hash chain content hash is keyless and therefore replayable by an attacker with storage write access (security M-3)
- Dashboard binds to `0.0.0.0` with no authentication; tighten before exposing beyond loopback (security H-4)
- Several dashboard `innerHTML` call sites still need defensive escaping (frontend C-1)
