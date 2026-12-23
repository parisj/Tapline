<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-dark.svg">
  <img src="docs/images/banner-light.svg" alt="Tapline. Runs your code on every new file, and shows how the results change over time." width="100%">
</picture>
</p>

[![CI](https://github.com/parisj/Tapline/actions/workflows/tests.yml/badge.svg)](https://github.com/parisj/Tapline/actions/workflows/tests.yml)

[See it in a minute](#see-it-in-a-minute) · [How it works](#how-it-works) · [Write a processor](#write-a-processor) · [Run the pipeline](#run-the-pipeline) · [Documentation](#documentation)

Tapline is a pipeline for work that never ends: images from a camera, scans from a machine, exports from another
system. It watches directories, runs a processor of yours on every new file, keeps what the processor produced, and
sums up its measurements minute by minute.

You write the processor, one Python class. Tapline brings the queue, the workers, the storage, the statistics and the
dashboard.

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/overview-dark.png">
  <img src="docs/screenshots/overview.png" alt="The overview: figures of the last hour, and one line per folder with its processor, its files over time and its latest result" width="100%">
</picture>
</p>

## See it in a minute

The demo shows the dashboard with made-up data. On Linux, [pixi](https://pixi.sh) is all it needs: no Docker, no
services.

```bash
git clone https://github.com/parisj/Tapline.git
cd Tapline
pixi run demo          # http://localhost:5007
```

To open it on another device, name an address of the machine: `pixi run demo --host 192.168.1.20`.

## How it works

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/architecture-dark.svg">
  <img src="docs/images/architecture-light.svg" alt="Directories, Kafka, Workers, MinIO and Dashboard in a row. Workers also feed Prometheus, which the dashboard reads, and the aggregation, which writes to MinIO." width="100%">
</picture>
</p>

| Part | What happens there | Code |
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

That is all. The folder and the processor have a line on the overview, `dark.png` can be seen for every task, and
`brightness` has a distribution. The flags say how a measurement is summed up:

| Flag | For | Shown as |
|---|---|---|
| `STATS` | Numbers | Mean, median, spread, 95th percentile |
| `HISTOGRAM` | Numbers | Distribution |
| `RATE` | Yes or no | Share, with a 95 % confidence interval |
| `TALLY` | Categories | Count per category |
| `SCATTER_ELLIPSE` | Positions `{"x": …, "y": …}` | Points, with an outline at two standard deviations |
| `DENSITY_MAP` | Positions | Heat map |

Processors for blobs, edges, contours, brightness, image quality and YOLO segmentation are included. More about all of
this: [docs/processors.md](docs/processors.md).

## The dashboard

Five pages, one question each. Every processor has the same colour marker on all of them, and every filter and open
file has its own address.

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
[docs/design.md](docs/design.md).

## Run the pipeline

You need Kafka, MinIO and Prometheus. The repository does not include a compose file that starts them yet, so this
assumes that they are running.

```bash
cp .env.example .env           # addresses and MinIO credentials
mkdir -p paths_test/path{0..7} # the watched directories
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

The dashboard has no sign-in and serves only the machine it runs on. [Operations](docs/operations.md#security) says how
to open it to others.

## What you can rely on

- **No result is lost silently.** A task counts as done only when its files are stored and Kafka has confirmed its
  events. After a crash or an outage, open work is done again.
- **The numbers are right.** Statistics match NumPy, broken values are left out and counted, and the dashboard says
  when it does not know something.
- **It is tested.** Unit tests for the pipeline, a real browser for the dashboard, and a test that runs the processor
  shown above and checks every command and link on this page.

What it does not do yet, such as a sign-in for the dashboard, is listed under
[Limits](docs/operations.md#limits) and [Security](docs/operations.md#security).

## Documentation

| Page | What it tells you |
|---|---|
| [Architecture](docs/architecture.md) | The way of a file, events, storage, delivery, interface |
| [Processors](docs/processors.md) | Write, register and configure your own code |
| [Operations](docs/operations.md) | Settings, security, monitoring, problems and limits |
| [Development](docs/development.md) | Set up, commands, structure, tests |
| [Design](docs/design.md) | How the dashboard looks, and why |
| [Contributing](docs/contributing.md) | How to help |
| [Changelog](CHANGELOG.md) | What changed |

## License

[PolyForm Noncommercial 1.0.0](LICENSE). You may use, change and share Tapline for any noncommercial purpose, such as
research, teaching and personal projects. For commercial use, please ask for a license in an
[issue](https://github.com/parisj/Tapline/issues).
