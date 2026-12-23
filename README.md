<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-dark.svg">
  <img src="docs/images/banner-light.svg" alt="Tapline. Runs your code on every new file, and shows how the results change over time." width="100%">
</picture>
</p>

[![CI](https://github.com/parisj/Tapline/actions/workflows/tests.yml/badge.svg)](https://github.com/parisj/Tapline/actions/workflows/tests.yml)

[Try it](#try-it) · [Run it](#run-it) · [Set it up](#set-it-up) · [Write a processor](#write-a-processor) · [How it works](#how-it-works) · [Documentation](#documentation)

Tapline watches folders and runs a processor of yours on every new file: an image from a camera, a scan from a machine,
an export from another system. It keeps what the processor produced and sums up its measurements minute by minute, so
that you see at once when something drifts.

You write the processor, one Python class. Tapline brings the queue, the workers, the storage, the statistics and the
dashboard.

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/overview-dark.png">
  <img src="docs/screenshots/overview.png" alt="The overview: figures of the last hour, and one line per folder with its processor, its files over time and its latest result" width="100%">
</picture>
</p>

## Try it

The demo is the real dashboard with made-up data. On Linux it needs nothing but [pixi](https://pixi.sh).

```bash
git clone https://github.com/parisj/Tapline.git
cd Tapline
pixi run demo          # http://localhost:5007
```

Everybody can look around. To change settings, sign in as `editor` with the password `tapline-demo`; `viewer` and
`admin` have the same one. Changes stay in the demo and are gone when it stops.

<table>
<tr>
<td width="50%" valign="top"><img src="docs/screenshots/task.png" alt="A task with its image"><br><b>What did a file produce?</b> Every result, with pictures.</td>
<td width="50%" valign="top"><img src="docs/screenshots/metric.png" alt="A metric with its distribution"><br><b>What was measured?</b> Mean, spread, distribution and course.</td>
</tr>
<tr>
<td width="50%" valign="top"><img src="docs/screenshots/edit.png" alt="A form with the settings of a processor"><br><b>How is it set?</b> Every setting explained, checked and editable.</td>
<td width="50%" valign="top"><img src="docs/screenshots/log.png" alt="The log of changes"><br><b>Who changed it?</b> Old value, new value, name, time and reason.</td>
</tr>
</table>

## Run it

You need [Kafka](https://kafka.apache.org), [MinIO](https://min.io) and [Prometheus](https://prometheus.io). They are
not part of this repository.

```bash
cp .env.example .env                    # addresses, and the keys of MinIO
mkdir -p input/{blob,edge}_detection input/{histogram,contour}_analysis input/image_quality
pixi run check-setup                    # is everything configured right?
pixi run user add ada --role admin      # the first administrator, with a first password
pixi run pipeline                       # ingest, workers and aggregation
pixi run dashboard                      # in a second terminal: http://localhost:5007
```

Put an image into `input/blob_detection`, and it appears in the dashboard a few seconds later. How to open the dashboard
to others, and what to watch: [docs/operations.md](docs/operations.md).

## Set it up

| You want to | In the dashboard | Or on the command line |
|---|---|---|
| Change a setting | Open the processor, *Edit* | Edit its file in [`src/config/algorithms`](src/config/algorithms) |
| Watch another folder | | `pixi run watch-folder input/line2 --processor blob_detection` |
| Add a processor | | `pixi run new-processor part_size --folder input/parts` |
| Manage users | *Setup*, *Users* | `pixi run user add eve --role editor` |
| Know whether everything is right | *Setup* | `pixi run check-setup` |

**Restart the pipeline after a change.** It reads its settings when it starts. *Setup* says whether the running pipeline
already uses what is shown.

**Nothing wrong gets in.** A processor declares its settings with their limits. The dashboard refuses a wrong value, and
the pipeline does not start with one: `detector.min_aera is not a setting. Did you mean detector.min_area?`

**Everything is logged.** Changes in the dashboard and in the files, users and sign-ins. Entries cannot be edited or
deleted in the dashboard.

| Role | May |
|---|---|
| Nobody signed in | Look at the dashboard |
| Viewer | Also read who changed which setting |
| Editor | Also change settings |
| Administrator | Also manage users and read who signed in |

The settings are text files in [`src/config`](src/config): [`pipeline.toml`](src/config/pipeline.toml) names the
folders, [`routes.toml`](src/config/routes.toml) their processors, and [`algorithms`](src/config/algorithms) holds the
settings of each. Passwords belong into `.env`. The whole list: [docs/operations.md](docs/operations.md#settings).

## Write a processor

One command creates a processor that works, with its settings, and lets it watch a folder:

```bash
pixi run new-processor brightness --folder input/brightness
```

Then make it yours in `src/algorithms/brightness.py`. This one measures how bright an image is and marks the dark parts:

```python
import cv2
import numpy as np

from src.algorithms.base import Processor
from src.algorithms.settings import Setting
from src.domain.evaluation import AggregationType
from src.domain.results import Artifact, Measurement, ProcessorResult


class Brightness(Processor):
    name = "brightness"
    version = "1.0.0"
    description = "Measures how bright an image is and marks the dark parts."
    settings = (Setting("dark_below", 60, "Grey level below which a pixel is dark", low=0, high=255),)

    def run(self, image_bytes, settings):
        gray = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_GRAYSCALE)
        dark = gray < self.values(settings)["dark_below"]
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

Its settings file holds what differs from the defaults, or all of them:

```toml
# src/config/algorithms/brightness.toml
dark_below = 60
```

Restart the pipeline and the dashboard. The folder has a line on the overview, `dark.png` belongs to every task,
`dark_below` can be changed in the dashboard, and `brightness` has a distribution. The flags say how a measurement is
summed up:

| Flag | For | Shown as |
|---|---|---|
| `STATS` | Numbers | Mean, median, spread, 95th percentile |
| `HISTOGRAM` | Numbers | Distribution |
| `RATE` | Yes or no | Share, with a 95 % confidence interval |
| `TALLY` | Categories | Count per category |
| `SCATTER_ELLIPSE` | Positions `{"x": …, "y": …}` | Points, with an outline at two standard deviations |
| `DENSITY_MAP` | Positions | Heat map |

Processors for blobs, edges, contours, brightness, image quality and YOLO segmentation are included. More:
[docs/processors.md](docs/processors.md).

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

Every part can stop and start on its own; what was not finished is done again. More:
[docs/architecture.md](docs/architecture.md).

## What you can rely on

- **No result is lost silently.** A file counts as done only when its results are stored and Kafka has confirmed its
  events.
- **The numbers are right.** Statistics match NumPy. Broken values are left out and counted. What cannot be read is shown
  as unknown, with the reason, and never as zero.
- **It is tested.** The pipeline, the dashboard in a real browser, and every command and example on this page.

And what it does not do: files that are still in a folder are processed again after a restart, one folder uses one worker
at a time, and looking at the dashboard needs no sign-in. All of it: [Limits](docs/operations.md#limits) and
[Security](docs/operations.md#security).

## Documentation

| Page | What it tells you |
|---|---|
| [Operations](docs/operations.md) | Settings, users, the log, security, monitoring, problems and limits |
| [Processors](docs/processors.md) | Write, declare and configure your own code |
| [Architecture](docs/architecture.md) | The way of a file, events, storage, delivery, interface |
| [Development](docs/development.md) | Set up, commands, structure, tests, contributing |
| [Changelog](CHANGELOG.md) | What changed |

## License

[PolyForm Noncommercial 1.0.0](LICENSE). You may use, change and share Tapline for any noncommercial purpose, such as
research, teaching and personal projects. For commercial use, please ask for a license in an
[issue](https://github.com/parisj/Tapline/issues).
