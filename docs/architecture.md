# Architecture

Tapline turns files into results and measurements. Three processes and a dashboard share the work. They talk through
Kafka and the storage, never directly, so each can stop and start without the others.

| Process | Module | Does |
|---|---|---|
| Pipeline | `src.app.main` | Watches the directories and runs the processors |
| Aggregation | `src.app.flink_aggregation` | Sums up measurements per metric and minute |
| Collector | `src.app.aggregate_sink` | Stores the raw values of the measurements, and the history of events |
| Dashboard | `src.visualization.api_server` | Shows what the storage and Prometheus hold |

`pixi run pipeline` starts the first three through a runner (`src.app.pipeline_runner`). The dashboard is started on
its own.

## The way of a file

0. A file on another device is copied into a folder of its own first (`src/clients`), over SSH, once it stands still. The
   steps after that do not know about it.
1. **Ingest** (`src/ingest`) finds a file in a watched directory and uses it once it did not change between two looks.
   The same content is processed once per directory, whatever its name or date. This is remembered in
   `data/ingest.db` as soon as Kafka has confirmed the task, so a restart does not begin from the start. A file that
   cannot be read, or whose task Kafka does not confirm, is tried again.
2. It publishes `TASK_CREATED` to Kafka. `src/config/routes.toml` says which processor and which settings belong to the
   directory.
3. A **worker** (`src/workers`) takes the task, reads the file and runs the processor. The file has to be inside the
   folder of the task and have the content it was found with.
4. It stores the files the processor returned in the storage, and publishes the result, one event per measurement, and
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

A task goes to a partition by the content of its file, and so do the events about it. The files of one directory are
shared by all workers this way, while the life of one task stays in one partition, in its order.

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
| `aggregates` | JSON summaries per metric and minute, with their values | `<processor>/<version>/<metric>/<YYYY-MM-DD>/<HHMMSS>-<short hash>.json` |
| `metric-values` | Raw values per metric and minute | The same |
| `audit` | The history of events, up to 500 in an object | `parts/<number of the first>.json`, and `head.json` |

The same file is stored once. If two tasks produced it, it belongs to the task that came first.

**Names in keys.** Names are free text. Everything but letters, digits, dot, dash and underscore becomes `%XX`, as in a
web address, so a name can be read back and two names never share a place. The same happens to a dot before another dot,
and to a name of two characters that looks like a folder of the old layout, such as `ab`. A name that is longer than 200
characters after that is cut and ends with its hash; the document has all of it.

**Reading.** The storage lists by prefix, in the order of the keys.

- Which metrics exist: the folders of the first three levels. No object is listed or read.
- One metric: its prefix. A time range: what began in it or up to an hour before, or a day before when windows are
  longer than an hour.
- The numbers in the list of metrics (count, sum, minimum, maximum) are metadata of the objects as well. SeaweedFS and MinIO return
  them with the listing, so the list reads no document. Another S3 storage does not; there the dashboard reads each
  document once and remembers the numbers.

**The short hash** tells documents of one window apart. It comes from the first measurement of every partition, so a
document that is written again after a crash replaces itself.

**Older results** have keys that are only a hash. `src/storage/migration.py` copies them to the new layout. Until that
is done the dashboard says that they are missing.

## Delivery

**At least once.** After a crash, work may run again. It is not skipped.

- A worker commits its position in Kafka only for tasks whose events Kafka has confirmed, after 10 tasks or 5 seconds.
- A task can take as long as it needs. After a second, its worker pauses its partitions and keeps answering Kafka. When
  a partition moves to another worker of the same process meanwhile, that one waits for the running task instead of
  starting it again.
- The aggregation and the collector commit a measurement only after it is stored. Several windows are open at a time, so
  measurements of a stored window can stand behind ones that still wait. The committed offset is then the first one that
  waits, and a note that Kafka keeps with it says which later ones are stored. The next reader skips those.
- A window that cannot be stored stays in memory and is tried again every 5 seconds. A process holds 100,000 measurements
  at most: it stores all windows early then, and when that fails, reading pauses and the rest stays in Kafka.
- When Kafka moves partitions to another process, stored windows are committed and the rest is dropped from memory, so
  that the next owner reads it again.
- A message that cannot be decoded is skipped, logged with its position, and counted.

A measurement can be counted twice when a process is killed between storing a window and committing it. Mostly it is not:
the document has the same key when it is written again.

## Statistics

Percentiles and standard deviation are those of NumPy (`percentile`, `std(ddof=1)`). NaN and infinite values are left
out and counted in `summary.non_finite_count`.

A window is a full minute of the clock. A measurement belongs to the minute of the time in its event, whenever it is
read, so a backlog spreads over the minutes it was measured in.

- A window is stored 10 seconds after its end (`allowed_lateness_sec`), or 10 seconds after it was opened when it belongs
  to a backlog.
- What arrives later becomes another document of the same window. So does what is read after a restart within the
  minute. Whoever reads a window adds its documents up: count and sum add, minimum and maximum combine.
- A time that is missing, unreadable or more than one minute ahead of the clock cannot be right. Such a measurement
  counts in the minute it is read, and the log says so. A time in the past is always believed.

## Stopping

The runner asks all processes to stop at the same time and passes on their output until they end. Each finishes and
commits what it can, and ends after 28 seconds at the latest, with an error if something is unfinished. What is left
after 35 seconds is killed. A process whose worker or search for files died stops with an error instead of running on
without it.

## Dashboard

A Flask application on the server waitress, with a JSON interface and a page of plain ES modules, without a build step. Figures about tasks
come from Prometheus, stored results from the storage, and what became of a single file from the history of events. A value that cannot be read is `null` in the interface and a dash on
the page. The page loads nothing from other servers and allows no inline script.

| Endpoint | Returns |
|---|---|
| `GET /api/status` | State of the pipeline, Kafka, the storage and Prometheus, each asked directly |
| `GET /api/overview?range=1h` | Figures and time series, in total and per processor (`1h`, `6h`, `24h`) |
| `GET /api/pipeline/processors?range=24h` | Processors with their directories and results |
| `GET /api/setup` | Folders, processors and settings as the files have them, what is wrong with them, and whether the pipeline uses them |
| `GET /api/signals?range=6h` | Every signal, that is a metric of a processor, with its value, usual range and course; every folder; what is irregular, since when, with what it was before, how the other places do and what it cost; the load and the pace of the workers |
| `GET /api/signals/values?metric=&processor=&group=&folder=&range=` | The same for each folder on its own. `affected` says of every trouble what it does to this metric, in its own places alone |
| `GET /api/comparison?metric=&algorithm=&time_range=` | A metric in every folder, in one group for each processor and version, with the folders that differ |
| `GET /api/files?processor=&folder=&state=&search=&since=&until=&limit=` | Files with their name, state, duration and reason of failure, from the newest part of the history. `complete` says whether that was all of it |
| `GET /api/files/latest`, `GET /api/files/<id>` | The newest file of every processor, and one file |
| `GET /api/files/<id>/preview` | The beginning of a table or a text, or the course of a sound, to be drawn |
| `GET /api/files/<id>/picture?size=small` | The file itself as a WebP, while it is still in its folder with the same content |
| `GET /api/tasks?processor=&limit=` | Recent tasks that stored a file |
| `GET /api/tasks/latest` | The most recent task of every processor |
| `GET /api/tasks/<id>/artifacts` | Files of a task |
| `GET /api/artifacts/view/<bucket>/<key>` | Content of a file, prepared for the page |
| `GET /api/artifact/<bucket>/<key>?raw=true` | The file itself, always as a download |
| `GET /api/thumbnail/<bucket>/<key>` | A preview of a PNG or JPEG, `?size=small` (the default), `medium` or `large` |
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

The signals (`src/visualization/services/signals.py`) come from the windows the aggregation stores. Each is read once, and
only its sums are kept in memory, for every minute of a day (`signal_store.py`). What is wrong is decided in
`attention.py`, from the files that came and the values that left their usual range, and what has one cause is joined.
`causes.py` and `evidence.py` explain it: every time and every number is computed from what was measured, counted and stored,
the same for everybody who looks, and what is not known is `null`.

The checks behind `/api/integrity` work for a few seconds per request and remember what they have seen, so a large storage
takes several requests. Until then the answer is `checking`, never `valid`. Something that was checked is read again when
the storage reports another version of it, or after a day. Files are named after the hash of their content, so each is
read and compared with its name (`src/audit/files.py`). Entries of the log of changes form a chain in the database
(`src/access/journal.py`), and all are computed again each time.

The interface for Claude (`src/visualization/routes/mcp.py`) keeps no state between requests and uses the same functions
as the dashboard, so the same checks and the same log apply. `src/setup/trial.py` runs processors in a process of their
own, and `src/setup/code.py` writes code, registry, routes and settings as one change.

## Why these parts

**Kafka** keeps tasks and measurements until someone has worked on them, and shares them between workers. **SeaweedFS**
stores files of any size, runs as one process and is free software under development. Tapline only speaks S3 with it,
so another server can take its place. **A small Python aggregation** handles every type
of measurement and needs no cluster; Flink SQL can replace it for numbers only (`TAPLINE_USE_FLINK_SQL=true`,
experimental).
