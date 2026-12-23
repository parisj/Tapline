# Requirements

What Tapline must do, and how we know it does. Each criterion is proven by at least one test that cites its id, or
names the open task that will build it. `pixi run trace` checks this in CI; `pixi run trace --matrix` prints the
table. How to write one: [process/planner.md](process/planner.md).

## Development

### REQ-DEV-1: Every behaviour is traceable

- **AC-DEV-1.1** A criterion with neither a test nor an open task fails the build.
- **AC-DEV-1.2** A test that cites an unknown or still open criterion fails the build.

### REQ-DEV-2: The parts are tested together

- **AC-DEV-2.1** CI runs the integration and end-to-end tests against real Kafka and MinIO, and fails when one is skipped. *(open: ci-services)*
- **AC-DEV-2.2** The compose file in the repository starts every service the quick start names. *(open: compose-stack)*
- **AC-DEV-2.3** The processor example in the README runs as written. *(open: compose-stack)*

## Ingest

### REQ-INGEST-1: Every new file becomes one task

- **AC-INGEST-1.1** A file that disappears or cannot be read does not stop the files after it. *(open: ingest-robustness)*
- **AC-INGEST-1.2** A file whose publish failed is tried again on the next scan. *(open: ingest-robustness)*
- **AC-INGEST-1.3** A restart on an unchanged directory creates no tasks. *(open: ingest-robustness)*
- **AC-INGEST-1.4** The same content in the same directory is processed once, whatever its name or date. *(open: ingest-robustness)*
- **AC-INGEST-1.5** 1,000 stable files are published in under 5 s. *(open: ingest-robustness)*
- **AC-INGEST-1.6** Every published task is counted in `tapline_tasks_created_total`. *(open: worker-delivery)*

## Tasks

### REQ-TASK-1: No task is lost

- **AC-TASK-1.1** A message that cannot be decoded is skipped and recorded, and the worker continues. *(open: worker-delivery)*
- **AC-TASK-1.2** An input offset is committed only after the events it produced were delivered. *(open: worker-delivery)*
- **AC-TASK-1.3** After a stop, the committed offset is the last processed one, on every partition. *(open: worker-delivery)*
- **AC-TASK-1.4** A batch commit covers every partition it processed. *(open: worker-delivery)*
- **AC-TASK-1.5** A worker thread that dies stops the process with an error instead of leaving it half alive. *(open: worker-delivery)*
- **AC-TASK-1.6** A task that runs longer than the poll interval runs once. *(open: long-tasks)*

### REQ-TASK-2: A task reports what really happened

- **AC-TASK-2.1** Any exception in a processor makes the task fail, with the original exception type. *(open: worker-delivery)*
- **AC-TASK-2.2** A task whose artifact could not be stored fails. *(open: worker-delivery)*
- **AC-TASK-2.3** Two directories can use the same processor with different settings. *(open: worker-delivery)*
- **AC-TASK-2.4** An image that cannot be decoded fails the task and produces no metrics. *(open: processor-correctness)*
- **AC-TASK-2.5** A processor rejects a setting it does not know. *(open: processor-correctness)*

### REQ-TASK-3: Work scales and stays contained

- **AC-TASK-3.1** Tasks from one directory are shared by several workers. *(open: partitioning)*
- **AC-TASK-3.2** A task whose path lies outside its directory, or whose content changed since ingest, fails. *(open: task-path-guard)*

## Aggregation

### REQ-AGG-1: Every measurement is counted once

- **AC-AGG-1.1** A window whose write fails is kept and written once storage is back. *(open: aggregation-delivery)*
- **AC-AGG-1.2** Offsets are committed after the window that contains them is stored, and only then. *(open: aggregation-delivery)*
- **AC-AGG-1.3** The last window is written when it ends, even if no further measurement arrives. *(open: aggregation-delivery)*
- **AC-AGG-1.4** A measurement belongs to the window of its own timestamp. *(open: event-time-windows)*
- **AC-AGG-1.5** The collector process exits with an error when its worker thread dies. *(open: aggregation-delivery)*

### REQ-AGG-2: The statistics are right

- **AC-AGG-2.1** Percentiles and standard deviation match NumPy's `percentile` and `std(ddof=1)`. *(open: aggregation-delivery)*
- **AC-AGG-2.2** Values that are not finite are left out, counted, and never written as invalid JSON. *(open: aggregation-delivery)*

## Storage

### REQ-STORE-1: Storage survives short outages and does not grow without limit

- **AC-STORE-1.1** A network error is retried; a permission error is not. *(open: aggregation-delivery)*
- **AC-STORE-1.2** Configured bucket names are used everywhere. *(open: aggregation-delivery)*
- **AC-STORE-1.3** Objects older than the configured retention are removed. *(open: storage-layout)*
- **AC-STORE-1.4** Reading one metric lists only that metric's objects. *(open: storage-layout)*

## Configuration

### REQ-CONF-1: One configuration reaches every component

- **AC-CONF-1.1** `KAFKA_BOOTSTRAP_SERVERS` and the SASL credentials in the environment override the file. *(open: aggregation-delivery)*
- **AC-CONF-1.2** Every Kafka consumer uses the configured security settings. *(open: aggregation-delivery)*

## Audit

### REQ-AUDIT-1: A changed history is detected

- **AC-AUDIT-1.1** Changing any field of an event makes verification fail. *(open: audit-chain)*
- **AC-AUDIT-1.2** Removing the first or the last event makes verification fail. *(open: audit-chain)*
- **AC-AUDIT-1.3** Parallel publishing and a restart leave one valid chain per source. *(open: audit-chain)*
- **AC-AUDIT-1.4** The audit log is stored, and the dashboard verifies the stored log. *(open: audit-chain)*

## Interface

### REQ-UI-1: The dashboard never invents a value

- **AC-UI-1.1** A value that cannot be read is shown as unknown, never as zero. *(open: dashboard-redesign)*
- **AC-UI-1.2** The state of each service comes from asking that service. *(open: dashboard-redesign)*
- **AC-UI-1.3** Success rate and duration per processor come from recorded results. *(open: dashboard-redesign)*
- **AC-UI-1.4** A metric stored by two writers is counted once. *(open: dashboard-redesign)*

### REQ-UI-2: The interface is quick to read and easy to use

- **AC-UI-2.1** Every page has its own address, and addresses from version 0.1.0 still lead to the right page. *(open: dashboard-redesign)*
- **AC-UI-2.2** Text and controls reach a contrast of 4.5:1 in the light and the dark theme. *(open: dashboard-redesign)*
- **AC-UI-2.3** No page scrolls sideways at 390 px. *(open: dashboard-redesign)*
- **AC-UI-2.4** Everything can be reached and used with the keyboard. *(open: dashboard-redesign)*

### REQ-UI-3: The dashboard is safe to open

- **AC-UI-3.1** Names and content from stored data are shown as text and never run as code. *(open: dashboard-redesign)*
- **AC-UI-3.2** The page loads nothing from other servers and allows no inline script. *(open: dashboard-redesign)*
- **AC-UI-3.3** The dashboard requires a sign-in before it listens beyond the local machine. *(open: dashboard-access)*

## Operations

### REQ-OPS-1: The operator can see and trust the system

- **AC-OPS-1.1** Every metric used in a Grafana panel or alert is exported and updated. *(open: monitoring)*
- **AC-OPS-1.2** When the pipeline process crashes, the runner prints its last output and exits with an error. *(open: runner-supervision)*
- **AC-OPS-1.3** When the Flink job cannot be submitted, aggregation falls back completely or stops with an error. *(open: flink-mode)*
