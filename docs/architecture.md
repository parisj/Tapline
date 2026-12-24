# Architecture

Tapline turns files into results and measurements. Three processes and a dashboard share the work. They talk through
Kafka and MinIO, never directly, so each can stop and start without the others.

| Process | Module | Does |
|---|---|---|
| Pipeline | `src.app.main` | Watches the directories and runs the processors |
| Aggregation | `src.app.flink_aggregation` | Sums up measurements per metric and minute |
| Collector | `src.app.aggregate_sink` | Stores the raw values of the measurements, and the history of events |
| Dashboard | `src.visualization.api_server` | Shows what MinIO and Prometheus hold |

`pixi run pipeline` starts the first three through a runner (`src.app.pipeline_runner`). The dashboard is started on
its own.

## The way of a file

0. A file on another device is copied into a folder of its own first (`src/clients`), over SSH, once it stands still. The
   steps after that do not know about it.
1. **Ingest** (`src/ingest`) finds a file in a watched directory and waits until it has stopped growing. A file with
   the same path, size and date as one seen in the last hour is skipped. One that cannot be read, or whose task
   Kafka does not confirm, is tried again.
2. It publishes `TASK_CREATED` to Kafka. `src/config/routes.toml` says which processor and which settings belong to the
   directory.
3. A **worker** (`src/workers`) takes the task, reads the file and runs the processor.
4. It stores the files the processor returned in MinIO, and publishes the result, one event per measurement, and
   `TASK_COMPLETED`. If anything fails on the way, it publishes `TASK_FAILED` with the original error instead.
5. Once Kafka has confirmed all events of the task, the worker marks the task as done.
6. The **aggregation** collects the measurements of a minute and stores one summary per metric. The **collector**
   stores the raw values of the same minute.

## Events

Every event has an id, a type, a source, a time and a payload (`src/domain/events.py`).

| Topic | Events |
|---|---|
| `tapline.tasks` | `TASK_CREATED`, `TASK_STARTED`, `TASK_COMPLETED`, `TASK_FAILED` |
| `tapline.results` | `RESULT_PRODUCED`, `ARTIFACT_STORED` |
| `tapline.metrics` | `METRIC_EMITTED` |
| `tapline.aggregates` | `AGGREGATE_COMPUTED` |
| `tapline.audit` | A copy of the task and result events, linked by hashes |

Every event has a hash over all its fields. The **recorder** (`src/app/audit_recorder.py`, a part of the collector)
reads `tapline.audit` and stores the events as one chain for all sources: each entry has a hash over its content and
over the hash of the entry before.

The chain is made where events are stored, not where they are published. Several threads and processes publish at the
same time, and none can know which event comes before its own. Kafka puts the events into one order, in partition 0, and
the recorder follows it. So a producer that is killed leaves no gap, and needs to know nothing after its next start. The
recorder keeps its position in Kafka inside of the log and goes on behind the last stored event. If two recorders run,
the storage refuses the write of the one that is behind, and that one reads the end again.

| What is done to the stored log | Noticed by |
|---|---|
| A field is changed, an event is removed, added or moved | The hashes |
| The first event is removed | The chain starts with entry 1 |
| The last event is removed | `head.json` has number and hash of the newest entry |
| Events were deleted in Kafka before they were stored | An entry in the log that says how many |

**Against whom this protects.** Against accidents, faults, and someone who changes single events. Not against someone who
may write everything in the storage: without signatures they can compute all hashes anew. The number and the hash of the
newest entry are shown for that reason. Noted at another place, they show later whether the log is still the same one.

The hash of events from version 0.1.0 covers the payload only. They are stored as they are and counted separately. What
is done to them after they were stored is noticed like everything else.

## Storage

| Bucket | Holds | Key |
|---|---|---|
| `artifacts` | Files the processors returned | SHA-256 of the content, as `ab/cd/<hash>` |
| `aggregates` | One JSON summary per metric and minute, with its values | SHA-256 of the content |
| `metric-values` | Raw values per metric and minute | SHA-256 of processor, metric, window and first message |
| `audit` | The history of events, up to 500 in an object | `parts/<number of the first>.json`, and `head.json` |

The same content is stored once. A file that two tasks produced identically belongs to the task that came first.

## Delivery

**At least once.** After a crash, work may run again. It is not skipped.

- A worker commits its position in Kafka only for tasks whose events Kafka has confirmed, after 10 tasks or 5 seconds.
- The aggregation and the collector commit a window only after it is stored.
- A window that cannot be stored stays in memory and is tried again every 5 seconds. When 100,000 measurements wait,
  reading pauses and the rest stays in Kafka.
- When Kafka moves partitions to another process, stored windows are committed and the rest is dropped from memory, so
  that the next owner reads it again.
- A message that cannot be decoded is skipped, logged with its position, and counted.

A measurement can be counted twice when a process ends between storing a window and committing it.

## Statistics

Percentiles and standard deviation are those of NumPy (`percentile`, `std(ddof=1)`). NaN and infinite values are left
out and counted in `summary.non_finite_count`. A window is a full minute of the clock at the time a measurement is
*read*, not when it was taken.

## Stopping

The runner asks all processes to stop at the same time and passes on their output until they end. Each finishes and
commits what it can, and ends after 28 seconds at the latest, with an error if something is unfinished. What is left
after 35 seconds is killed. A process whose worker or search for files died stops with an error instead of running on
without it.

## Dashboard

A Flask application on the server waitress, with a JSON interface and a page of plain ES modules, without a build step. Figures about tasks
come from Prometheus, stored results from MinIO. A value that cannot be read is `null` in the interface and a dash on
the page. The page loads nothing from other servers and allows no inline script.

| Endpoint | Returns |
|---|---|
| `GET /api/status` | State of the pipeline, Kafka, MinIO and Prometheus, each asked directly |
| `GET /api/overview?range=1h` | Figures and time series, in total and per processor (`1h`, `6h`, `24h`) |
| `GET /api/pipeline/processors?range=24h` | Processors with their directories and results |
| `GET /api/setup` | Folders, processors and settings as the files have them, what is wrong with them, and whether the pipeline uses them |
| `GET /api/tasks?processor=&limit=` | Recent tasks that stored a file |
| `GET /api/tasks/latest` | The most recent task of every processor |
| `GET /api/tasks/<id>/artifacts` | Files of a task |
| `GET /api/artifacts/view/<bucket>/<key>` | Content of a file, prepared for the page |
| `GET /api/artifact/<bucket>/<key>?raw=true` | The file itself, always as a download |
| `GET /api/thumbnail/<bucket>/<key>` | A small preview of a PNG or JPEG |
| `GET /api/metrics?time_range=60` | Metrics with their summary, for the last minutes |
| `GET /api/metrics/<name>/data` | Values, distribution and statistics of one metric |
| `GET /api/buckets`, `GET /api/audit/verify` | Size of the storage, check of the event history |
| `GET /api/integrity` | Whether events, files and the log of changes still fit their hashes |
| `GET`, `POST`, `DELETE /api/session` | Who is signed in, and whether looking needs it; sign in; sign out |
| `POST /api/session/password` | Change the own password |
| `POST /api/settings` | Change settings (`editor`) |
| `POST /api/trial` | Compare other settings on the newest files (`editor`) |
| `GET /api/processors/<name>/code` | Code of a processor (`developer`) |
| `POST /api/folders`, `DELETE /api/folders/<key>` | Watch a folder, stop watching it (`developer`) |
| `GET`, `POST /api/clients`, `DELETE /api/clients/<name>`, `POST /api/clients/<name>/check` | Other devices (`developer`) |
| `GET`, `POST /api/keys`, `DELETE /api/keys/<id>` | The own access keys |
| `POST /mcp` | Model Context Protocol, with an access key |
| `GET /api/log` | The log (`viewer`; users and sign-ins for `admin`) |
| `GET`, `POST /api/users`, `PATCH /api/users/<name>`, `POST /api/users/<name>/password` | Manage users (`admin`) |
| `GET /api/health` | Whether the server itself runs |

When looking needs a user, every request without a session is refused before it reaches its endpoint
(`refuse_strangers` in `src/visualization/routes/access.py`). The few exceptions are listed there, so a new endpoint is
protected from the start.

The setup is read from the files for every request (`src/setup/review.py`). At its start the pipeline publishes a
fingerprint of its settings as the metric `tapline_config_info`; the dashboard compares it with the files.

Users, sessions and the log are in one SQLite file (`src/access`). Passwords are stored as scrypt hashes and session
tokens as SHA-256. The session is a cookie no script can read and other websites do not send. A request that changes
something also needs a header only the own page can set. The role is read from the database for every request. A
settings file is written aside and put in place at once, inside the transaction that adds the entry to the log
(`src/setup/edit.py`).

The checks behind `/api/integrity` work for a few seconds per request and remember what they have seen, so a large storage
takes several requests. Until then the answer is `checking`, never `valid`. Something that was checked is read again when
the storage reports another version of it, or after a day. Files are named after the hash of their content, so each is
read and compared with its name (`src/audit/files.py`). Entries of the log of changes form a chain in the database
(`src/access/journal.py`), and all are computed again each time.

The interface for Claude (`src/visualization/routes/mcp.py`) keeps no state between requests and uses the same functions
as the dashboard, so the same checks and the same log apply. `src/setup/trial.py` runs processors in a process of their
own, and `src/setup/code.py` writes code, registry, routes and settings as one change.

## Why these parts

**Kafka** keeps tasks and measurements until someone has worked on them, and shares them between workers. **MinIO**
stores files of any size, speaks the S3 protocol and runs anywhere. **A small Python aggregation** handles every type
of measurement and needs no cluster; Flink SQL can replace it for numbers only (`TAPLINE_USE_FLINK_SQL=true`,
experimental).
