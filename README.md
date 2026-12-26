<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-dark.svg">
  <img src="docs/images/banner-light.svg" alt="Tapline. Runs your code on every new file, and shows how the results change over time." width="100%">
</picture>
</p>

[![CI](https://github.com/parisj/Tapline/actions/workflows/tests.yml/badge.svg)](https://github.com/parisj/Tapline/actions/workflows/tests.yml)

[Try it](#try-it) · [Run it](#run-it) · [Set it up](#set-it-up) · [Write a processor](#write-a-processor) · [Work with Claude](#work-with-claude) · [How it works](#how-it-works) · [Documentation](#documentation)

Tapline watches folders, here and on other devices, and runs code of yours on every new file: a picture, a table, a log, a
recording, whatever your code can read. It keeps what your code measured, learns what is usual, and shows you when
something is not.

You write one Python class. Tapline brings the queue, the workers, the storage, the statistics and the dashboard.

<p>
<a href="docs/video/tapline.mp4"><img src="docs/video/tapline.webp" alt="A film of 91 seconds: a camera, a machine, a server, a line, an export and a label printer write files. Bundles of thin lines run from them to one place, the last one after a command, and where they meet the logo of Tapline opens. Then a row for each: its file, the code that runs on it, the value and its course. One course leaves its usual range, among 1,058 folders of which 27 need a look, and leads through the control center to the file. Then a walk through the platform: signals, files, processors and devices. After that an algorithm as one class, a setting that is tried before it is saved, Claude that is connected over MCP and changes a setting, the four roles, the log of changes and the check of the files by their hashes" width="100%"></a>
</p>

## What you see

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/control-dark.png">
  <img src="docs/screenshots/control.png" alt="The control center: a line that got too quiet with its course and its usual range, below it hosts whose files fail and machines that stopped sending. At the side the signals that are as usual, and how much work is done" width="100%">
</picture>
</p>

**The control center says how much, compared with what, and since when.** The value and how far it is outside its usual
range, what it was before, and how the other places do. What has one cause is one entry, also when it concerns 20
folders. Everything that is as usual stands beside it. It fits on one screen, with 5 folders or 2,000.

<table>
<tr>
<td width="50%" valign="top"><img src="docs/screenshots/signal.png" alt="One signal: failed files over time above the course of the value, all places on one scale, the file with the line that cannot be read, and what changed"><br><b>What happened there?</b> The course, all places on one scale, a file that shows the reason, and what changed.</td>
<td width="50%" valign="top"><img src="docs/screenshots/files.png" alt="The list of files, and the open one beside it"><br><b>What became of a file?</b> Every file with what is in it, what was measured, or the reason why it failed.</td>
</tr>
<tr>
<td width="50%" valign="top"><img src="docs/screenshots/values.png" alt="All folders that measure the same, next to each other on one scale"><br><b>How are the values spread?</b> Mean, median and extremes, place by place and all together.</td>
<td width="50%" valign="top"><img src="docs/screenshots/edit.png" alt="Settings of a processor, with a comparison of what they would measure"><br><b>What if?</b> Try other settings on your files before you save them.</td>
</tr>
<tr>
<td width="50%" valign="top"><img src="docs/screenshots/log.png" alt="The log of changes"><br><b>Who changed it?</b> Old value, new value, name, time and reason.</td>
<td width="50%" valign="top"><img src="docs/screenshots/security.png" alt="The page Security, with the state of the stored files, the event history and the log of changes"><br><b>Is it still what was stored?</b> Files, events and changes, checked by their hashes.</td>
</tr>
</table>

## Try it

The demo is the real dashboard with made-up files in 48 folders. On Linux it needs nothing but [pixi](https://pixi.sh).

```bash
git clone https://github.com/parisj/Tapline.git
cd Tapline
pixi run demo          # http://localhost:5007
pixi run demo --large  # the same with more than 1,000 folders
```

Everybody can look around. To change settings, sign in as `editor` with the password `tapline-demo`; `viewer`,
`developer` and `admin` have the same one. Changes stay in the demo and are gone when it stops.

<kbd>Ctrl</kbd> <kbd>K</kbd> finds pages, signals, places, settings and files. A file opens beside the page you are on,
<kbd>↑</kbd> and <kbd>↓</kbd> go to the next one, <kbd>Esc</kbd> closes it. The arrows also lead
through the control center, and <kbd>←</kbd> <kbd>→</kbd> read a chart.

## Run it

You need Linux, and Docker or Podman with Compose. They run [Kafka](https://kafka.apache.org),
[SeaweedFS](https://github.com/seaweedfs/seaweedfs) and [Prometheus](https://prometheus.io) for you, on your own machine.

```bash
cp .env.example .env                    # then fill in the two keys and the password
pixi run services                       # Kafka, SeaweedFS and Prometheus
mkdir -p input/{blob,edge}_detection input/{histogram,contour}_analysis input/image_quality
pixi run check-setup                    # is everything configured right?
pixi run user add ada --role admin      # the first administrator, with a first password
pixi run pipeline                       # ingest, workers and aggregation
pixi run dashboard                      # in a second terminal: http://localhost:5007
```

Put an image into `input/blob_detection`, and it appears in the dashboard a few seconds later. For other files, let one of
the processors [below](#write-a-processor) watch a folder. How to open the dashboard
to others, and what to watch: [docs/operations.md](docs/operations.md).

## Set it up

| You want to | In the dashboard | Or on the command line |
|---|---|---|
| Change a setting | *Processors*, the processor, *Settings*, *Edit*. *Try it* shows first what would change | Edit its file in [`src/config/algorithms`](src/config/algorithms) |
| Watch another folder | *Settings*, *Pipeline*, *Add a folder* | `pixi run watch-folder input/line2 --processor blob_detection` |
| Watch a folder on another device | *Settings*, *Pipeline*, *Add a client*, then the folder | `pixi run add-client line_pc 192.168.1.30 --user camera` |
| Add a processor | With Claude | `pixi run new-processor part_size --folder input/parts` |
| Manage users | *Settings*, *Users* | `pixi run user add eve --role editor` |
| Know whether everything is right | *Settings*, *Pipeline* | `pixi run check-setup` |

**Restart the pipeline after a change.** It reads its settings when it starts. *Pipeline* says whether the running one
already uses what is shown.

**Folders on other devices.** Give the address of the device and a user there. Tapline connects over SSH, copies new files
and processes them like all others. Nothing has to be installed on the device, and nothing is changed there.

**Nothing wrong gets in.** A processor declares its settings with their limits. The dashboard refuses a wrong value, and
the pipeline does not start with one: `detector.min_aera is not a setting. Did you mean detector.min_area?`

**Everything is logged.** Changes in the dashboard and in the files, users and sign-ins. Entries cannot be edited or
deleted in the dashboard.

| Role | May |
|---|---|
| Nobody signed in | Look at the dashboard |
| Viewer | Also read who changed which setting |
| Editor | Also change settings, and try them |
| Developer | Also write processors, and add folders and devices |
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

    def run(self, data, settings):
        gray = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
        dark = gray < self.values(settings)["dark_below"]
        marked = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        marked[dark] = (138, 115, 229)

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

Restart the pipeline and the dashboard. `brightness` is a signal with its course and, after two hours, its usual range.
`dark.png` stands beside every file, and `dark_below` can be changed in the dashboard. The flags say how a measurement is
summed up:

| Flag | For | Shown as |
|---|---|---|
| `STATS` | Numbers | Mean, median, spread, 95th percentile |
| `HISTOGRAM` | Numbers | Distribution |
| `RATE` | Yes or no | Share, with a 95 % confidence interval |
| `TALLY` | Categories | Count per category |
| `SCATTER_ELLIPSE` | Positions `{"x": …, "y": …}` | Points, with an outline at two standard deviations |
| `DENSITY_MAP` | Positions | Heat map |

**Any file will do.** A processor gets the bytes of the file and says which endings it reads, such as
`files = (".csv",)`. Tables, texts, WAV sound and pictures are shown in the dashboard. Included are:

| Processor | Measures |
|---|---|
| `table_check` | Missing values in CSV files, and whether columns of numbers hold numbers |
| `log_scan` | Errors per 1,000 lines of a log |
| `vibration` | Level and main frequency of a sensor, from a CSV file |
| `sound_level` | Loudness and silence of WAV files |
| `blob_detection`, `edge_detection`, `contour_analysis`, `histogram_analysis`, `image_quality` | Pictures |
| `model_yolo_segmentation` | Objects in pictures, with YOLO |

More: [docs/processors.md](docs/processors.md).

## Work with Claude

Claude can look at the pipeline, try settings on your files, change them, and write processors, with the rights of the
person who connects it. In the dashboard, open *Account* and create an access key. It gives you the command:

```bash
claude mcp add --transport http tapline http://localhost:5007/mcp --header "Authorization: Bearer <key>"
```

Then ask for what you need: "Edges are found in empty images. Which setting would help?" Claude tries it on the newest
files, shows both results, and saves only what its key allows. Every change is in the log, as "ada via Claude", with the
reason. Nothing is used before you restart the pipeline.

Writing processors means running code on your machine. It needs the role developer, and `DASHBOARD_ALLOW_CODE=true`
where the dashboard runs. More: [docs/operations.md](docs/operations.md#claude).

## How it works

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/architecture-dark.svg">
  <img src="docs/images/architecture-light.svg" alt="Directories, Kafka, Workers, Storage and Dashboard in a row. Workers also feed Prometheus, which the dashboard reads, and the aggregation, which writes to the storage." width="100%">
</picture>
</p>

| Part | What happens there | Code |
|---|---|---|
| **Directories** | A file that has stopped growing becomes a task. The directory decides which processor runs | [`src/ingest`](src/ingest), [`src/dispatch`](src/dispatch) |
| **Kafka** | Tasks, results and measurements are events that wait until someone has time for them | [`src/streaming`](src/streaming) |
| **Workers** | A pool of threads runs the processors | [`src/workers`](src/workers), [`src/algorithms`](src/algorithms) |
| **Storage** | [SeaweedFS](https://github.com/seaweedfs/seaweedfs), or another S3 server. Files are stored under the hash of their content, so the same result is kept once | [`src/storage`](src/storage) |
| **Aggregation** | Measurements become one summary per metric and minute | [`src/app/flink_aggregation.py`](src/app/flink_aggregation.py) |
| **Dashboard** | Shows what the storage and Prometheus hold | [`src/visualization`](src/visualization) |

Every part can stop and start on its own; what was not finished is done again. More:
[docs/architecture.md](docs/architecture.md).

## What you can rely on

- **No result is lost silently.** A file counts as done only when its results are stored and Kafka has confirmed its
  events.
- **The numbers are right.** Statistics match NumPy. Broken values are left out and counted. What cannot be read is shown
  as unknown, with the reason, and never as zero. A usual range is only said after two hours of values.
- **It is tested.** The pipeline, the dashboard in a real browser, and every command and example on this page.

And what it does not do: a single failed file is not tried again by itself, and stored results are kept without an end.
All of it: [Limits](docs/operations.md#limits) and [Security](docs/operations.md#security).

## Documentation

| Page | What it tells you |
|---|---|
| [Operations](docs/operations.md) | Settings, users, the log, Claude, security, monitoring, problems and limits |
| [Processors](docs/processors.md) | Write, declare and configure your own code |
| [Architecture](docs/architecture.md) | The way of a file, events, storage, delivery, interface |
| [Development](docs/development.md) | Set up, commands, structure, tests, contributing |
| [Changelog](CHANGELOG.md) | What changed |

## License

[PolyForm Noncommercial 1.0.0](LICENSE). You may use, change and share Tapline for any noncommercial purpose, such as
research, teaching and personal projects. For commercial use, please ask for a license in an
[issue](https://github.com/parisj/Tapline/issues).

The music in the film is ["Startup"](https://www.free-stock-music.com/alex-productions-minimal-technology-corporate-startup.html)
by [Alex-Productions](https://onsound.eu/), promoted by [free-stock-music.com](https://www.free-stock-music.com) and released under
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). It is shortened, and its beginning is louder.
