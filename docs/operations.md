# Operations

## What it needs

| Service | Default address | Needed for |
|---|---|---|
| Kafka | `localhost:9092` | Everything |
| SeaweedFS, or another S3 storage | `localhost:9000` | Everything |
| Prometheus | `localhost:9091` | Figures and history in the dashboard |
| Grafana | `localhost:3000` | Optional. More detail over a longer time |

[`compose.yaml`](../compose.yaml) starts them on a machine with Linux, with Docker (Compose 2 or later) or with Podman
and podman-compose 1.6 or later:

| Command | Does |
|---|---|
| `pixi run services` | Starts Kafka, SeaweedFS and Prometheus, and waits until they work |
| `pixi run services --profile observability` | Also starts Grafana. Sign in as `admin` |
| `pixi run services-down` | Stops them all. The data stays in the volumes `tapline_*` |

It takes the keys of the storage and the password of Grafana from `.env` and starts nothing while one is missing. Only this
machine reaches the services. One node of Kafka and one disk are no protection against a broken machine: use services
of your own when you need that. How the storage is set up, and how to move to it from MinIO: [Storage](#storage).

With services of your own, let Prometheus read the pipeline on port 8000 and the aggregation on port 8001.

At its start the pipeline waits for Kafka and creates the topics that are missing, with the partitions in `kafka.toml`.
A partition is read by one worker, so the topic of the tasks needs at least as many partitions as there are workers. A
topic that exists is never changed. When it has too few partitions, the log says so; add some with the tools of Kafka:

```bash
kafka-topics.sh --bootstrap-server localhost:9092 --alter --topic tapline.tasks --partitions 32
```

## Storage

Tapline ships with [SeaweedFS](https://github.com/seaweedfs/seaweedfs) (Apache 2.0). Every S3 server that supports
conditional writes (`If-Match`, `If-None-Match`) works. An existing MinIO keeps working, but it has not been developed
since April 2026. The settings are called `MINIO_…` and `minio.toml` for all of them.

What `compose.yaml` does with SeaweedFS:

- **Only its S3 port can be reached**, from this machine and with the keys. Its other parts, master, volume and filer,
  ask nobody for a password, so they listen inside the container only. Do not publish their ports, 9333, 8080, 8888 and
  the same plus 10000.
- **What is confirmed is on the disk.** SeaweedFS leaves that to the operating system unless told otherwise, and a power
  cut could take results of files Tapline counts as done. The service switches it on for all buckets at every start. With
  a SeaweedFS of your own, run once in `weed shell`: `fs.configure -locationPrefix=/buckets/ -fsync -apply`.
- It sends no usage statistics to its makers.
- Its own metrics are not collected: their port has no password either. Trouble with the storage shows as failed tasks.

### Move from MinIO

This copies everything with [rclone](https://rclone.org) and changes nothing in MinIO:

1. Stop the pipeline and the dashboard. When MinIO runs on port 9000 of this machine, start it on another one, here 9100.
2. Fill `.env` with the keys for the new storage, and `pixi run services`.
3. Copy, with the keys of both:

   ```bash
   export RCLONE_CONFIG_OLD_TYPE=s3 RCLONE_CONFIG_OLD_PROVIDER=Minio RCLONE_CONFIG_OLD_ENDPOINT=http://localhost:9100
   export RCLONE_CONFIG_OLD_ACCESS_KEY_ID=... RCLONE_CONFIG_OLD_SECRET_ACCESS_KEY=...
   export RCLONE_CONFIG_NEW_TYPE=s3 RCLONE_CONFIG_NEW_PROVIDER=SeaweedFS RCLONE_CONFIG_NEW_ENDPOINT=http://localhost:9000
   export RCLONE_CONFIG_NEW_ACCESS_KEY_ID=... RCLONE_CONFIG_NEW_SECRET_ACCESS_KEY=...
   pixi exec rclone copy old: new: --metadata --checksum --progress
   pixi exec rclone check old: new: --one-way
   ```

   `--metadata` is needed: it takes along which task and processor a file belongs to. The first command can be repeated;
   it copies only what is missing.
4. Start the pipeline and the dashboard. Keep MinIO until you have seen your tasks and metrics.

The storage dates every object with the time of the copy, so older results show that time. Metrics keep theirs.

## Maintenance

| Command | Does |
|---|---|
| `pixi run check-setup` | Reads all settings, prints every folder with its processor, and names everything that is wrong |
| `pixi run watch-folder <folder> --processor <name>` | Lets a processor watch one more folder |
| `pixi run add-client <name> <address> --user <user>` | Adds another device. Then `watch-folder <folder there> --processor <name> --client <name>` |
| `pixi run new-processor <name> --folder <folder>` | Creates a processor and lets it watch a folder |
| `pixi run reprocess <folder key>` | Forgets what was processed in a folder, so that all files in it are processed again. A running pipeline begins at once |
| `pixi run user add <name> --role <role>` | Creates a user and prints the first password |
| `pixi run user password <name>` | Gives someone a new first password, also when no administrator can sign in |
| `pixi run user list` | Shows all users |
| `pixi run migrate-storage` | Copies results from before the readable keys to their new place, see [Older results](#older-results) |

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
  followed, and files with endings the processor does not read are left alone.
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
sign-ins of Kafka and the storage can only be changed in the files: whoever changes one decides where passwords are sent. The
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

Users, sessions, the log, the key for other devices, what was copied from them and what was processed (`ingest.db`)
are in the directory `data`, readable by its owner only. **Back up the whole directory**; the newest entries can be in the file next to `dashboard.db`.
`TAPLINE_DATA_DIR` puts it elsewhere, on a local disk. Entries are never removed.

## Older results

Tapline used to store the measurements under keys that were only a hash. The dashboard does not show those results, and
says so where the values of a signal are shown. To bring them back:

1. Update and restart the pipeline, so that nothing writes the old keys any more.
2. `pixi run migrate-storage` copies them. It says how many it copied, which it left alone and why. It may run while the
   pipeline runs, and can be interrupted and repeated. The storage needs room for both.
3. Look at the results. Then `pixi run migrate-storage --delete-old` reads every copy back and deletes the old one.

After step 2 the dashboard takes the copies for complete. If a Tapline from before the change ran again since, repeat it.
Files in the bucket `artifacts` keep their keys.

## How long results are kept

For ever, unless you say otherwise. `[retention]` in `minio.toml` has a number of days for each bucket, and 0 keeps
everything. When the pipeline starts, it gives each bucket a rule with the id `tapline-retention`, and **the storage then
deletes older objects by itself**. The log names every bucket with its number of days. 0 removes the rule. Rules with
other ids are not touched. If the storage refuses, the log has an error and everything is kept.

The section `[lifecycle]` of earlier versions has no effect, now as before. They shipped it with 30 and 90 days, so a
file that still has it would otherwise begin to delete.

The age counts from when an object was written, so a copy made by `migrate-storage` starts anew. When `metric-values` is
kept for a shorter time than `aggregates`, a longer range shows distribution and percentiles of the values that are left.

## The history of events

The collector stores a copy of all task and result events in the bucket `audit`, and the page *Security* says whether they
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
| `TAPLINE_DATA_DIR` | Where users, sessions, the log and what was processed are kept. Default `data` |
| `PROMETHEUS_URL` | Address of Prometheus, for the dashboard. Default `http://localhost:9091` |
| `TAPLINE_USE_FLINK_SQL`, `FLINK_REST_URL` | `true` lets Flink aggregate, and where it answers. See [Flink](#flink-experimental) |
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
| | `[topics] jobs_partitions` and the others | Partitions of a topic when it is created |
| `minio.toml` | `[connection] secure` | HTTPS to the storage |
| | `[buckets]` | Names of the buckets |
| | `[retention]` | Days after which the storage deletes objects, see [How long results are kept](#how-long-results-are-kept) |
| `flink.toml` | `[windows] tumbling_size_sec` | Length of a window |
| | `[windows] allowed_lateness_sec` | How long after its end a window waits for late measurements |
| | `[kafka] bootstrap_servers` | Address of Kafka as a Flink cluster sees it |
| `observability.toml` | `[metrics] port`, `[tracing]`, `[logging]` | Metrics, traces and logs |
| `dashboard.toml` | `[access] reading` | Who may look: `auto`, `open` or `signed_in`. See [Users](#users) |
| | `[links]` | Links from the System page to other tools |

What earlier versions had in these files and is not listed here is ignored. You can delete it.

## Flink (experimental)

With `TAPLINE_USE_FLINK_SQL=true` a Flink cluster sums up the measurements instead of the Python aggregation, numbers
only. The pipeline submits the job `tapline-metric-aggregation` when it starts, through `docker exec` in the container
`flink-jobmanager`; `pixi run run-flink-job` does the same by hand. The container needs `flink-connector-kafka` and
`kafka-clients` in its `lib`.

- The job counts as running when Flink shows it with all of its tasks several times in a row. Otherwise it is cancelled
  and the Python aggregation does all of the work. If it cannot be cancelled, or Flink stops answering, the pipeline ends
  with an error. A job that fails later is not noticed: watch it in Flink.
- It uses the topics and the `[security]` settings of `kafka.toml`: TLS with PEM files, and SASL with `PLAIN`,
  `SCRAM-SHA-256` or `SCRAM-SHA-512`. A private key has to be PKCS #8.
- Passwords and keys go to the SQL client over standard input. They are in a file only its owner can read while the client
  runs, and in no log of Tapline. The cluster knows them afterwards, so let only those reach it who may.
- A job that runs already keeps its settings. After a change, cancel it in Flink and restart the pipeline.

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
- Use TLS and SASL for Kafka and HTTPS for the storage outside of a trusted network. Whoever can write to the task topic can
  make a worker process any file in the watched folders, but no other: a path that leads out of the folder of its task,
  also through a link, fails with `OutsideFolderError`.
- The metrics on ports 8000 and 8001 are open to the network.

## Watch it

The control center shows what needs somebody, for any number of folders, with a number, what it is compared
with, and since when. Folders below the same one, such as `input/bern/machine_1` and `input/bern/machine_2`, belong
together, and so do those of one device.

| It shows | When |
|---|---|
| *42 %, 49 of 116 files failed since 13:39* | A file failed among the last few of a folder. Over once 5 steps of 2 minutes with files had no failure |
| *28 min since the last file at 13:49* | Nothing came for at least 10 minutes and for more than twice the longest pause the folder made repeatedly in the last 6 hours |
| *−33.2 dB, 7.6 dB below usual since 12:57* | The last three known steps of 10 minutes, or more, are outside of the usual range |
| *No connection* | The last look at a device failed |
| *12 min behind* | More than 5 minutes of work are waiting |
| *Nothing finished* | Files wait now and did 10 minutes ago, and none was finished in between |

**What is usual** is said for every number in every folder, from its means over 10 minutes in the last 24 hours: their
median, plus and minus 3.5 times the usual distance from it (the median distance, made comparable with a standard
deviation), and at least 2 % of the median. It takes two hours of values, all by the version of the processor the folder uses. A new level becomes the usual one after half a
day. Shares, such as *in focus*, have a range too, but leaving it is no problem: of a few files a share jumps by chance.

What begins within 10 minutes with the same problem is one entry: two folders or more of a group with the same processor,
half of a group or of all folders with one processor but at least three, or three quarters of all. After 6 hours without a
file a folder counts as not in use and is no longer a problem.

**The counters and the measurements name the folder since this version.** What was measured before has no course for single
folders, and neither has what the Flink job writes. After a start the dashboard reads the measurements of the last 24 hours
once. With 2,000 folders that takes about 10 seconds of computing, and every minute a third of a second after that.

| Metric | Watch for |
|---|---|
| `tapline_pipeline_up` | Missing, or 0 at the pipeline's address |
| `tapline_tasks_failed_total` | Growth. Labels name the folder, the processor and the type of error |
| `tapline_tasks_created_total` against `tapline_tasks_completed_total` | A growing gap: tasks pile up |
| `tapline_client_up` | 0: a device cannot be read |
| `tapline_task_duration_seconds` | Processors that become slow |
| `tapline_kafka_consume_errors_total` | Messages that could not be read |
| `tapline_kafka_produce_errors_total` | Events Kafka did not take |

The rules in [`observability/alerts.yml`](../observability/alerts.yml) watch the first four of them:

| Alert | Fires when |
|---|---|
| `TaplinePipelineSilent` | The pipeline has not reported for 2 minutes |
| `TaplineTasksFail` | A task failed in the last 10 minutes |
| `TaplineTasksPileUp` | The number of waiting tasks has been rising for 15 minutes |
| `TaplineTasksStuck` | Tasks wait, and none has been finished for 20 minutes |
| `TaplineClientUnreachable` | A device could not be read for 5 minutes |

The Prometheus of `compose.yaml` uses them and shows them at `http://localhost:9091/alerts`. **It sends no messages.**
For that, connect an [Alertmanager](https://prometheus.io/docs/alerting/latest/alertmanager/) in
`observability/prometheus.yml`. The number of waiting tasks counts from the start of the pipeline, so it is too low when
tasks from an earlier run were still waiting then.

Grafana has one dashboard, *Tapline*: tasks, failures, durations, Kafka, the aggregation and other devices.

Run the pipeline under a supervisor that restarts it, such as systemd. When it cannot do its work, it stops all its
processes, shows its last output and ends with an error. After a restart it goes on where it left off. It ends with 0
only when it was asked to stop.

## When something is wrong

| You see | It means | Do |
|---|---|---|
| "Prometheus does not answer, so the figures are unknown" | Figures cannot be read. Tasks may run normally | Check Prometheus |
| "The storage does not answer" | It is away. Aggregation waits, tasks with files fail | Start it. The aggregation catches up. `pixi run reprocess <folder key>` runs the whole folder again, also the failed files |
| Pipeline is "Down", "Not reporting" | The process does not run, or Prometheus does not read port 8000 | Check the process, then the target in Prometheus |
| The pipeline ends right after the start | The setup is wrong, and the log names what | `pixi run check-setup`, and fix what it lists |
| Saving says the file cannot be written | The dashboard may not write to `src/config` | Change the permissions, or edit the file |
| "There are results from before the storage was reorganised" | They have old keys and are not shown | `pixi run migrate-storage` |
| Nobody can sign in as administrator | | `pixi run user password <name>` on the machine of the dashboard |
| A client is "Not reachable" | The device is off, or does not let Tapline in | Open the client, *Check the connection*. It says why |
| Tasks fail for one processor only | The error type is in the metric and in `TASK_FAILED` | Look at the log of the pipeline for the task id |
| A task fails with `FileChangedError` | The file was changed between finding and processing it | Nothing. The new content gets a task of its own |
| A task fails with `OutsideFolderError` | The file is a link to a place outside of the folder, or the path of the folder was changed while tasks were waiting | Copy the file into the folder. After a changed path, `pixi run reprocess <folder key>` |
| Nothing happens for a file | Its ending is not one of those under *Files* in the settings of its processor, or a file with the same content was processed in this folder | Check the ending, or `pixi run reprocess <folder key>` |
| The log says that `ingest.db` cannot be used | What was processed is unknown. The broken file is kept as `ingest.db.broken` | Nothing. Files still in the folders can be processed again |

## Limits

- A folder can only be processed again as a whole. A single failed file is not tried again by itself.
- What was processed is remembered without an end, with about 200 bytes per file. If the machine crashes between
  the confirmation of Kafka and the entry, the files of that moment are processed twice.
- Files of a directory are processed at the same time, so they do not finish in the order in which they came.
- A task that runs while its partition moves to another *process* runs there again. Between the workers of one pipeline
  this does not happen, however long a task takes. A stop waits 12 seconds for running tasks; longer ones begin again
  after the next start.
- A new file is found by its name, with every look into the folders. When a processed file gets another content under the
  same name, this is noticed later the more files there are: after about 2 seconds with 20,000 files, half a minute at
  most.
- The dashboard shows a new result after up to 10 seconds. After a longer outage, measurements that arrive late for older
  windows appear within 5 minutes.
- The included processors read images with 8 bits per channel. 16 bits are scaled down, and transparency is ignored.
- The list of metrics covers the newest 40,000 documents, shared by all metrics: 33 hours with 20 metrics.
  The page of a metric reads the values of its newest 10,000 documents, about a week. The page *Files*
  covers the newest 12,000 events, about 2,000 files. The dashboard says so when there are more.
- The Flink mode sums up numbers only, and has not been tried on a cluster since it got its security settings.
