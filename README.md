<img src="docs/images/banner.svg" alt="Tapline: many streams, one line" width="100%">

<p align="center">
  <b>Drop a file into a folder. Your code runs on it. See what came out, and how it changes over time.</b>
</p>

<p align="center">
  <a href="https://github.com/parisj/Tapline/actions/workflows/tests.yml"><img src="https://github.com/parisj/Tapline/actions/workflows/tests.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.12-2f6bea" alt="Python 3.12">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-PolyForm%20Noncommercial-7a4fc9" alt="License: PolyForm Noncommercial 1.0.0"></a>
</p>

<p align="center">
  <a href="#see-it-in-a-minute">See it</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#write-a-processor">Write a processor</a> ·
  <a href="#run-the-pipeline">Run it</a> ·
  <a href="#documentation">Documentation</a>
</p>

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/overview-dark.png">
  <img src="docs/screenshots/overview.png" alt="The overview: every processor is a stream, as wide as its share of the tasks, and failures branch off" width="100%">
</picture>
</p>

Tapline is a pipeline for work that never ends: images from a camera, scans from a machine, exports from another
system. It watches directories, runs a processor of yours on every new file, keeps what the processor produced, and
sums up its measurements minute by minute.

You write the processor, one Python class. Tapline brings the queue, the workers, the storage, the statistics and the
dashboard.

## See it in a minute

The demo shows the dashboard with made-up data. On Linux, [pixi](https://pixi.sh) is all it needs: no Docker, no
services.

```bash
git clone https://github.com/parisj/Tapline.git
cd Tapline
pixi run demo          # http://localhost:5007
```

## How it works

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/architecture-dark.svg">
  <img src="docs/images/architecture-light.svg" alt="Directories, Kafka, Workers, MinIO and Dashboard on one line. Aggregation branches off between Workers and MinIO, Prometheus between Workers and Dashboard." width="100%">
</picture>
</p>

| Station | What happens there | Code |
|---|---|---|
| **Directories** | A file that has stopped growing becomes a task. The directory decides which processor runs | [`src/ingest`](src/ingest), [`src/dispatch`](src/dispatch) |
| **Kafka** | Tasks, results and measurements are events that wait until someone has time for them | [`src/streaming`](src/streaming) |
| **Workers** | A pool of threads runs the processors | [`src/workers`](src/workers), [`src/algorithms`](src/algorithms) |
| **MinIO** | Files are stored under the hash of their content, so the same result is kept once | [`src/storage`](src/storage) |
| **Aggregation** | Measurements become one summary per metric and minute | [`src/app/flink_aggregation.py`](src/app/flink_aggregation.py) |
| **Dashboard** | Shows what MinIO and Prometheus hold | [`src/visualization`](src/visualization) |

More in [docs/architecture.md](docs/architecture.md).

## Write a processor

A processor gets the bytes of a file and returns measurements and files. This one measures how bright an image is and
marks the dark parts:

```python
import cv2
import numpy as np

from src.algorithms.base import Processor
from src.domain.evaluation import AggregationType
from src.domain.results import Artifact, Measurement, ProcessorResult


class Brightness(Processor):
    name = "brightness"
    version = "1.0.0"

    def run(self, image_bytes, settings):
        gray = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_GRAYSCALE)
        dark = gray < settings["dark_below"]
        marked = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        marked[dark] = (64, 87, 228)

        png = cv2.imencode(".png", marked)[1].tobytes()

        summary = AggregationType.STATS | AggregationType.HISTOGRAM
        return ProcessorResult(
            metrics={
                "brightness": Measurement(float(gray.mean()), summary),
                "is_dark": Measurement(bool(dark.mean() > 0.5), AggregationType.RATE),
            },
            artifacts=[Artifact("dark.png", "image/png", png)],
        )
```

Register the class in [`src/algorithms/registry.py`](src/algorithms/registry.py), send a directory to it in
[`src/config/routes.toml`](src/config/routes.toml), and give it settings:

```toml
[route.path0]
algorithm = "brightness"
version = "1.0.0"
settings = "algorithms/brightness.toml"
```

```toml
# src/config/algorithms/brightness.toml
dark_below = 60
```

That is all. The processor has its own colour in the dashboard, `dark.png` can be seen next to every task, and
`brightness` has a distribution. The flags say how a measurement is summed up:

| Flag | For | Shown as |
|---|---|---|
| `STATS` | Numbers | Mean, median, spread, 95th percentile |
| `HISTOGRAM` | Numbers | Distribution |
| `RATE` | Yes or no | Share, with a 95 % confidence interval |
| `TALLY` | Categories | Count per category |
| `SCATTER_ELLIPSE` | Positions `{"x": …, "y": …}` | Points, with an outline at two standard deviations |
| `DENSITY_MAP` | Positions | Heat map |

Six processors for images are included, for blobs, edges, contours, histograms, quality and a simple probe. A seventh
runs YOLO segmentation in the pixi environment `ml`.

## The dashboard

Five pages, one question each. Every processor keeps its colour on all of them, and every filter and open file has its
own address.

<table>
<tr>
<td width="50%" valign="top"><img src="docs/screenshots/task.png" alt="A task with its image"><br><b>Tasks.</b> What did a task produce?</td>
<td width="50%" valign="top"><img src="docs/screenshots/metric.png" alt="A metric with its distribution"><br><b>Metrics.</b> What did the processors measure?</td>
</tr>
<tr>
<td width="50%" valign="top"><img src="docs/screenshots/processors.png" alt="All processors with their results"><br><b>Processors.</b> Which one watches what, and how well does it work?</td>
<td width="50%" valign="top"><img src="docs/screenshots/system.png" alt="The state of every service"><br><b>System.</b> Is everything it depends on working?</td>
</tr>
</table>

It never guesses. A number that cannot be read is shown as unknown, with the reason, and never as zero. It works on a
phone and by keyboard, in a light and a dark theme, and loads nothing from other servers. How it is designed:
[docs/design-system.md](docs/design-system.md).

## Run the pipeline

You need Kafka, MinIO and Prometheus. The repository does not include a compose file that starts them yet, so this
assumes that they are running.

```bash
cp .env.example .env           # addresses and MinIO credentials
pixi run pipeline              # ingest, workers and aggregation
pixi run dashboard             # in a second terminal: http://localhost:5007
```

Put an image into `paths_test/path2`, and it appears in the dashboard a few seconds later.

| File in `src/config` | Decides |
|---|---|
| [`pipeline.toml`](src/config/pipeline.toml) | Watched directories, number of workers |
| [`routes.toml`](src/config/routes.toml) | Which processor runs for which directory |
| [`algorithms/`](src/config/algorithms) | Settings of each processor |
| [`kafka.toml`](src/config/kafka.toml), [`minio.toml`](src/config/minio.toml) | Connections, TLS, buckets |
| [`dashboard.toml`](src/config/dashboard.toml) | Links to other tools |

> [!IMPORTANT]
> The dashboard has no sign-in yet and listens on all network interfaces. Run it in a network you trust.

## How it is built

- **Every promise has a test.** [docs/requirements.md](docs/requirements.md) lists what Tapline must do as criteria
  with ids. Tests cite them, and the build fails when one has neither a test nor an open task.
- **The interface is tested in a real browser**, in both themes, on phone width, by keyboard and with services down.
- **What is shown here runs.** A test executes the processor above and checks every command and link on this page.
- **Decisions are written down**, with the reason: [docs/decisions.md](docs/decisions.md).

```bash
pixi run check                 # lint, format, types, criteria, unit tests, security
pixi run -e ui test-ui         # the interface in a browser
```

## Status

Tapline is at version 0.1.0 and in active development. The open criteria in
[docs/requirements.md](docs/requirements.md) are the honest list of what is missing. The most important ones today: a
compose file, a sign-in for the dashboard, integration tests against real services in CI, and an audit log that
detects every change.

## Documentation

| Page | What it tells you |
|---|---|
| [Architecture](docs/architecture.md) | Components, events and data flow |
| [Development](docs/development.md) | Set up, run and debug |
| [Requirements](docs/requirements.md) | What it must do, and what proves it |
| [Decisions](docs/decisions.md) | What was decided, and why |
| [Design system](docs/design-system.md) | Colours, type, charts and words |
| [Contributing](docs/contributing.md) | How to help. For people and coding agents: [AGENTS.md](AGENTS.md) |
| [Changelog](CHANGELOG.md) | What changed |

## License

[PolyForm Noncommercial 1.0.0](LICENSE). You may use, change and share Tapline for any noncommercial purpose, such as
research, teaching and personal projects. For commercial use, please ask for a license in an
[issue](https://github.com/parisj/Tapline/issues).
