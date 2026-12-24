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
| `pixi run add-client <name> <address> --user <user>` | Adds another device. Then `watch-folder <folder there> --processor <name> --client <name>` |
| `pixi run new-processor <name> --folder <folder>` | Creates a processor and lets it watch a folder |
| `pixi run user add <name> --role <role>` | Creates a user and prints the first password |
| `pixi run user password <name>` | Gives someone a new first password, also when no administrator can sign in |
| `pixi run user list` | Shows all users |

After a change, restart the pipeline. It reads the files only when it starts, and refuses to start when something is
wrong. The page *Pipeline* of the dashboard compares the files with what the pipeline started with:

| It says | It means |
|---|---|
| The pipeline runs with these settings | The files are in use |
| The files were changed after the pipeline started | Restart it to use them |
| The pipeline does not start with these files | Fix what is listed. A pipeline that is running goes on with the old settings |
| The pipeline does not say which settings it uses | It does not run, or Prometheus does not reach it |

The comparison covers the files, without passwords. It does not cover environment variables.

To stop watching a folder, choose *Stop* on the page *Pipeline*, or remove its line from `[directories]` and its
`[route.…]` section. The files, the settings and the results stay.

## Folders on other devices

A client is another device whose folders are watched, such as the computer next to a camera. On the page *Pipeline*:

1. *Add a client*: its IP address, a name for it, and a user on it who may read the folder. SSH has to be switched on
   there: the service sshd on Linux, Remote Login on a Mac, OpenSSH Server on Windows. The machine of Tapline needs the
   program `ssh`.
2. *Let Tapline in*: run the command shown there once on the device. It adds the key of Tapline, with which files can be
   read and nothing else. *Check the connection* says whether it works.
3. *Add a folder*: the client, the whole path there, and the processor. Then restart the pipeline.

What happens then:

- The pipeline looks every 5 seconds. A file is copied when it did not change between two looks, into
  `input/<client>_<folder>`, and processed like any other. Folders below it are included, up to 8 levels. Links are not
  followed, and other endings than those in `allowed_image_exts` are left alone.
- Files that are there already are copied too. A changed file is copied and processed again.
- What was copied is remembered in `data/clients`, so you can move copies away and they do not come back.
- A device that is switched off holds up nobody. It is tried again, after a minute at the latest. The page *Pipeline* and
  the metric `tapline_client_up` say whether it can be read.
- Copying stops while less than 1 GB is free on the disk.

When a client is added, Tapline remembers the key the device shows. Compare the fingerprint with the device if others
could stand between them in the network. A device that shows another key later is not connected to; if you set it up
anew, remove the client and add it again. The own key of Tapline is in `data/ssh`, readable by its owner only.

## Users

Changing something needs a user. Looking needs one as soon as others can reach the dashboard: when `DASHBOARD_HOST` is
not this machine, or when it is behind a proxy. `[access] reading` in `src/config/dashboard.toml` decides it:

| `reading` | Who may look |
|---|---|
| `"auto"` | Everybody while the dashboard listens only on this machine, otherwise only who is signed in. The default |
| `"open"` | Everybody who reaches the dashboard |
| `"signed_in"` | Only who is signed in, also on this machine |

Without a session the server then answers nothing but the empty page, the sign-in and `/api/health`. The role `viewer` is
enough to look. Access keys for Claude work as before. Restart the dashboard after a change.

| Role | May |
|---|---|
| `viewer` | Look at everything, and read who changed which setting |
| `editor` | Also change settings, and try them on files |
| `developer` | Also add folders and clients, read code, and write processors by way of Claude. Code needs `DASHBOARD_ALLOW_CODE` too |
| `admin` | Also manage users, and read who signed in and who changed users |

- There is no default user. Create the first administrator with `pixi run user add ada --role admin`.
- A new user gets a first password, shown once. The dashboard lets them do nothing before they chose their own, with at
  least 12 characters.
- A role counts at once. Switching someone off or giving them a new password ends their sessions and access keys. Users
  are not deleted, because the log names them. One administrator always remains.
- A session ends after 12 hours without use, and after 7 days.
- After 5 wrong attempts for a name, or 30 for any names, that address has to wait up to 15 minutes. Others do not.

## Changing settings in the dashboard

An editor can change the settings of every processor in use, and those of the pipeline: endings, times, number of workers
and length of a window. Comments in the files stay; a list with comments between its values has to be changed by hand. All
values of a form are written, or none when one is wrong. Someone else's change in the meantime is not overwritten.

Folders and clients need the role `developer`, because whoever adds one decides which files are read. Addresses and
sign-ins of Kafka and MinIO can only be changed in the files: whoever changes one decides where passwords are sent. The
same holds for the model files of `model_yolo_segmentation` and `model_inference`, because such a file can contain code,
and for texts a processor did not declare. Processors of your own mark such settings with `only_in_file=True`.

*Try it* runs the processor on the 5 newest files of the folder, with the settings in the file and with the new ones, and
shows both results. Nothing is saved. It runs on the machine of the dashboard, one trial at a time, for at most 60
seconds per run, and the folder has to be there.

The dashboard needs permission to write to `src/config`. Without it, saving is refused with that reason.

## Claude

The dashboard speaks the Model Context Protocol at `/mcp`, versions 2026-07-28 and 2025-03-26 to 2025-11-25. Everyone
who can sign in can create access keys under *Account*.

- A key belongs to a user and has a role. What it may do is the smaller of both, looked up for every request. It is valid
  for 30, 90 or 365 days, can be removed at any time, and can do nothing but this: no users, no keys, no passwords.
- A key is shown once and stored as a hash. It begins with `tapline_`, so that a scanner for secrets finds one that got
  into a file.
- The log names the user, the key and the reason for every change.

| Tool | Role |
|---|---|
| `get_overview`, `get_processor`, `processor_guide`, `get_log`, `check_integrity` | `viewer` |
| `evaluate_processor`, `change_settings` | `editor` |
| `watch_folder`, `stop_watching`, `add_client`, `check_client`, `read_processor_code` | `developer` |
| `create_processor`, `change_processor_code`, and `evaluate_processor` with new code | `developer`, and `DASHBOARD_ALLOW_CODE` |

**Think before you switch on `DASHBOARD_ALLOW_CODE`.** Whoever has a developer's password or key can then run code as
the user of the dashboard and of the pipeline, and read what this user can read. New code is first tried in a process of
its own, with limited time and memory, without the passwords from the environment, and without writing files. That
protects against mistakes, not against intent: code can start other programs, and once it is saved the dashboard and the
pipeline load it themselves. Every run of new code is logged with its lines before it begins. Give the role to those who
may work on that machine anyway.

What Claude reads, such as names of files, can contain text meant to mislead it. Give a key no more rights than the work
needs, and let Claude ask before it changes something.

A new or changed processor is used after a restart of the pipeline. The dashboard knows it at once.

## The log

*Log* shows who changed what, when, from which value to which, and why. Changed code is there with its lines. It also
holds changes made directly in the files: the dashboard compares them every 5 seconds while it runs, and at its start
with what it knew before. For those it knows the time it noticed them, but not who it was. A value that was changed and
changed back between two looks is not seen, and neither are changes of `.env` or of settings files outside of
`src/config`. Values whose name says password, secret, token or key, and addresses with a password in them, are shown
and logged as "hidden".

A change and its entry are stored together, and a change that cannot be logged is taken back. If the machine stops in
just that moment, the change is logged at the next start as one made in the files. The database refuses to change or
delete entries. This protects against mistakes and against users of the dashboard, not against someone with access to
the file. Each entry also has a hash over its content and the entry before, so a change made in the file by hand is
noticed. Whoever can write the file can compute all hashes anew, though. To notice that too, note the hash of the newest
entry at another place from time to time. Entries from before this was introduced are not covered, and are counted.

Users, sessions, the log, the key for other devices and what was copied from them are in the directory `data`, readable
by its owner only. **Back up the whole directory**; the newest entries can be in the file next to `dashboard.db`.
`TAPLINE_DATA_DIR` puts it elsewhere, on a local disk. Entries are never removed.

## The history of events

The collector stores a copy of all task and result events in the bucket `audit`, and the page *System* says whether they
are complete and unchanged. [Architecture](architecture.md#events) explains what this can show and what it cannot.

- **Let no lifecycle rule delete objects in this bucket.** A history without its beginning looks like one that was changed.
- While the storage is away, events wait in Kafka for as long as Kafka keeps them, by default 7 days. Events that Kafka
  deletes before they are stored are counted as missing, and the history stays *incomplete*.
- When the end of the log was changed, the recorder goes on behind it with an entry that says so. The history then stays
  *changed or damaged*, also when it is put back later.
- To begin a new history, stop the pipeline, move the content of the bucket away, and restart pipeline and dashboard. The
  events Kafka still has are stored again.
- Tapline creates the bucket when its key may. Otherwise create it before you start this version.

## Settings

Addresses and secrets come from the environment or from `.env`, everything else from `src/config`.

| Variable | Meaning |
|---|---|
| `KAFKA_BOOTSTRAP_SERVERS` | Address of Kafka |
| `KAFKA_SASL_USERNAME`, `KAFKA_SASL_PASSWORD` | Sign-in to Kafka. Set `protocol` and `sasl_mechanism` in `kafka.toml` |
| `MINIO_ENDPOINT`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY` | Address and keys of the storage. The keys are required |
| `DASHBOARD_HOST` | Address the dashboard listens on. Default `127.0.0.1`. With another one, looking needs a user |
| `DASHBOARD_ALLOW_CODE` | `true` lets developers write processors through Claude. Default off |
| `DASHBOARD_BEHIND_PROXY` | `true` when exactly one proxy is in front of the dashboard, so that its headers `X-Forwarded-For` and `X-Forwarded-Proto` are believed. Looking then needs a user |
| `TAPLINE_DATA_DIR` | Where users, sessions and the log are kept. Default `data` |
| `PROMETHEUS_URL` | Address of Prometheus, for the dashboard. Default `http://localhost:9091` |
| `LOG_LEVEL`, `LOG_FILE` | How much is logged, and to which file |

| File | Setting | Meaning |
|---|---|---|
| `pipeline.toml` | `[directories]` | Watched folders |
| | `[readiness] stable_window_sec` | How long a file must not change before it is used |
| | `[workers] max_workers` | Number of workers, or `auto` |
| | `[workers] commit_batch_size` | Tasks between two commits |
| `clients.toml` | `[client.<name>]`, `[folder.<folder>]` | Other devices, and which of their folders are watched |
| `routes.toml` | `[route.<folder>]` | Processor, version and settings file of a folder |
| `algorithms/*.toml` | | Settings of the processors. Their meaning is on the page of each processor |
| `kafka.toml` | `[security]` | TLS and SASL |
| `minio.toml` | `[connection] secure` | HTTPS to the storage |
| | `[buckets]` | Names of the buckets |
| `flink.toml` | `[windows] tumbling_size_sec` | Length of a window |
| `observability.toml` | `[metrics] port`, `[tracing]`, `[logging]` | Metrics, traces and logs |
| `dashboard.toml` | `[access] reading` | Who may look: `auto`, `open` or `signed_in`. See [Users](#users) |
| | `[links]` | Links from the System page to other tools |

These settings can be found in the files and are **not applied yet**: retention and maximum object size in
`minio.toml`, partitions and schema registry in `kafka.toml`, `queue_maxsize` and `[evaluation]` in `pipeline.toml`,
and most of `flink.toml` without Flink.

## Security

- **On this machine looking needs no sign-in**, so everybody who can use the machine sees results, settings, folders and
  addresses, but no passwords. Say `reading = "signed_in"` if they should not. On another address, or behind a proxy that
  is announced with `DASHBOARD_BEHIND_PROXY`, a sign-in is needed. **Do not put a proxy in front without that variable**:
  the dashboard cannot notice it, and would be open to everybody. With `reading = "open"` it is open on purpose.
- **Use HTTPS when others use it.** The dashboard speaks HTTP, and passwords would cross the network readable. Put a proxy
  with HTTPS in front of it, set `DASHBOARD_BEHIND_PROXY=true`, and set `DASHBOARD_HOST` to an address only the proxy
  reaches. Without that variable all users seem to have the address of the proxy, and one of them can block the others by
  guessing passwords. Without a proxy leave it out: then anybody could make up an address.
- **Code from the dashboard is off** unless `DASHBOARD_ALLOW_CODE` says otherwise. See [Claude](#claude).
- It runs on the server waitress, with 32 requests at the same time. When it is stopped, running requests have 5 seconds
  to finish.
- Use TLS and SASL for Kafka and HTTPS for MinIO outside of a trusted network. Whoever can write to the task topic can
  make a worker read any file it has access to.
- The metrics on ports 8000 and 8001 are open to the network.

## Watch it

| Metric | Watch for |
|---|---|
| `tapline_pipeline_up` | Missing, or 0 at the pipeline's address |
| `tapline_tasks_failed_total` | Growth. Labels name the processor and the type of error |
| `tapline_tasks_created_total` against `tapline_tasks_completed_total` | A growing gap: tasks pile up |
| `tapline_client_up` | 0: a device cannot be read |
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
| Saving says the file cannot be written | The dashboard may not write to `src/config` | Change the permissions, or edit the file |
| Nobody can sign in as administrator | | `pixi run user password <name>` on the machine of the dashboard |
| A client is "Not reachable" | The device is off, or does not let Tapline in | Open the client, *Check the connection*. It says why |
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
