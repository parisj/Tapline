# Operations

## What it needs

| Service | Default address | Needed for |
|---|---|---|
| Kafka | `localhost:9092` | Everything |
| MinIO, or another S3 storage | `localhost:9000` | Everything |
| Prometheus | `localhost:9091` | Figures and history in the dashboard |
| Grafana, Loki, Jaeger | | Optional. Dashboards and settings are in [`observability/`](../observability) |

Let Prometheus read the pipeline on port 8000 and the aggregation on port 8001. Kafka creates missing topics with its
own default number of partitions. Create the topics yourself when more than one worker should share the load; see
"Limits".

## Maintenance

| Command | Does |
|---|---|
| `pixi run check-setup` | Reads all settings, prints every folder with its processor, and names everything that is wrong |
| `pixi run watch-folder <folder> --processor <name>` | Lets a processor watch one more folder |
| `pixi run new-processor <name> --folder <folder>` | Creates a processor and lets it watch a folder |

After a change, restart the pipeline. It reads the files only when it starts, and refuses to start when something is
wrong. The *Setup* page of the dashboard compares the files with what the pipeline started with:

| It says | It means |
|---|---|
| The pipeline runs with these settings | The files are in use |
| The files were changed after the pipeline started | Restart it to use them |
| The pipeline does not start with these files | Fix what is listed. A pipeline that is running goes on with the old settings |
| The pipeline does not say which settings it uses | It does not run, or Prometheus does not reach it |

The comparison covers the files, without passwords. It does not cover environment variables. The page shows settings and
does not change them, because the dashboard has no sign-in. Whoever can open it can read folders and addresses, but no
passwords.

To stop watching a folder, remove its line from `[directories]` and its `[route.…]` section. Results stay in the storage.

## Settings

Addresses and secrets come from the environment or from `.env`, everything else from `src/config`.

| Variable | Meaning |
|---|---|
| `KAFKA_BOOTSTRAP_SERVERS` | Address of Kafka |
| `KAFKA_SASL_USERNAME`, `KAFKA_SASL_PASSWORD` | Sign-in to Kafka. Set `protocol` and `sasl_mechanism` in `kafka.toml` |
| `MINIO_ENDPOINT`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY` | Address and keys of the storage. The keys are required |
| `DASHBOARD_HOST` | Address the dashboard listens on. Default `127.0.0.1` |
| `PROMETHEUS_URL` | Address of Prometheus, for the dashboard. Default `http://localhost:9091` |
| `LOG_LEVEL`, `LOG_FILE` | How much is logged, and to which file |

| File | Setting | Meaning |
|---|---|---|
| `pipeline.toml` | `[directories]` | Watched folders |
| | `[readiness] stable_window_sec` | How long a file must not change before it is used |
| | `[workers] max_workers` | Number of workers, or `auto` |
| | `[workers] commit_batch_size` | Tasks between two commits |
| `routes.toml` | `[route.<folder>]` | Processor, version and settings file of a folder |
| `algorithms/*.toml` | | Settings of the processors. Their meaning is on the page of each processor |
| `kafka.toml` | `[security]` | TLS and SASL |
| `minio.toml` | `[connection] secure` | HTTPS to the storage |
| | `[buckets]` | Names of the buckets |
| `flink.toml` | `[windows] tumbling_size_sec` | Length of a window |
| `observability.toml` | `[metrics] port`, `[tracing]`, `[logging]` | Metrics, traces and logs |
| `dashboard.toml` | `[links]` | Links from the System page to other tools |

These settings can be found in the files and are **not applied yet**: retention and maximum object size in
`minio.toml`, partitions and schema registry in `kafka.toml`, `queue_maxsize` and `[evaluation]` in `pipeline.toml`,
and most of `flink.toml` without Flink.

## Security

- **The dashboard has no sign-in.** It serves the local machine unless `DASHBOARD_HOST` says otherwise. Put a proxy with
  a sign-in in front of it before you open it to others, and set `DASHBOARD_HOST` to an address only the proxy reaches.
- It runs on the server built into Flask, which is meant for a few users.
- Use TLS and SASL for Kafka and HTTPS for MinIO outside of a trusted network. Whoever can write to the task topic can
  make a worker read any file it has access to.
- The metrics on ports 8000 and 8001 are open to the network.

## Watch it

| Metric | Watch for |
|---|---|
| `tapline_pipeline_up` | Missing, or 0 at the pipeline's address |
| `tapline_tasks_failed_total` | Growth. Labels name the processor and the type of error |
| `tapline_tasks_created_total` against `tapline_tasks_completed_total` | A growing gap: tasks pile up |
| `tapline_task_duration_seconds` | Processors that become slow |
| `tapline_kafka_consume_errors_total` | Messages that could not be read |
| `tapline_kafka_produce_errors_total` | Events Kafka did not take |

Run the pipeline under a supervisor that restarts it, such as systemd. It ends with an error when it cannot do its
work, and starts again where it left off.

## When something is wrong

| You see | It means | Do |
|---|---|---|
| "Prometheus does not answer, so the figures are unknown" | Figures cannot be read. Tasks may run normally | Check Prometheus |
| "The storage does not answer" | MinIO is away. Aggregation waits, tasks with files fail | Start MinIO. The aggregation catches up; put failed files in again |
| Pipeline is "Down", "Not reporting" | The process does not run, or Prometheus does not read port 8000 | Check the process, then the target in Prometheus |
| The pipeline ends right after the start | The setup is wrong, and the log names what | `pixi run check-setup`, and fix what it lists |
| Tasks fail for one processor only | The error type is in the metric and in `TASK_FAILED` | Look at the log of the pipeline for the task id |
| Nothing happens for a file | Its ending is not in `allowed_image_exts`, or it was seen in the last hour | Check the ending, or change the file |

## Limits

- After a restart of the pipeline, every file still in the directories is processed again. Move files away once they
  are done.
- One directory is worked on by one worker at a time, whatever `max_workers` says. Use more directories to use more
  workers.
- A task may take 5 minutes at most. A longer one is given to another worker and runs twice.
- An image that cannot be decoded counts as completed for the included processors, with 0 as result.
- The dashboard reads the first 10,000 objects of a bucket and says so when there are more. Nothing is deleted
  automatically: set a lifecycle rule in MinIO.
- After a pause, measurements that waited in Kafka are summed up in the minute they are read.
- The Flink SQL mode supports neither TLS nor SASL.
