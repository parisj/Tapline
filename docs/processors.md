# Processors

A processor is a Python class that gets the bytes of one file, of any kind, and returns measurements and files. The
[README](../README.md#write-a-processor) shows a complete one.

## The contract

```python
class Processor:
    name: str
    version: str
    description: str               # one sentence for the dashboard
    settings: tuple[Setting, ...]  # what its settings file may contain
    leading: str                   # the measurement that stands for the processor; without it the first number by name
    files: tuple[str, ...]         # endings of the files it reads, such as (".csv",), or ("*",) for every file

    def initialize(self, settings) -> None: ...            # once per directory, before the first file
    def run(self, data, settings) -> ProcessorResult: ...
```

- `initialize` loads models and prepares what every file needs.
- `run` computes. It does not write files, open connections or start threads. Several workers may call it at the same
  time on the same instance, so it must not change the instance.
- `files` can be left out. Then the processor gets the files with the endings in `pipeline.toml`. A folder can name
  others with `files = [".csv"]` in `routes.toml`.
- An exception fails the task and is shown with its type. Raise one when the input cannot be used. When its text names a
  place, as in `Row 3: "n/a" is not a number` or `Line 12 is not valid UTF-8`, the dashboard marks that row or line.
  `decode_image` from `src/algorithms/image.py` does so for a file that is no image.
- `self.values(settings)` gives every declared setting by its name, with the default for those the file leaves out.
- Name and version identify results. Raise the version when the results change.

## Add one

```bash
pixi run new-processor part_size --folder input/parts
```

This writes a processor that works and measures the size of a file. Change it into yours, run `pixi run check-setup`,
and restart the pipeline and the dashboard. The command does what you can also do by hand:

| File | What belongs there |
|---|---|
| `src/algorithms/part_size.py` | The class |
| `src/algorithms/registry.py` | A line in `PROCESSORS`: name, version, and where the class is |
| `src/config/algorithms/part_size.toml` | Its settings |
| `src/config/pipeline.toml` | The folder, under `[directories]` |
| `src/config/routes.toml` | `[route.<folder>]`: which processor and settings file the folder uses |

To use a processor for one more folder:

```bash
pixi run watch-folder input/line2 --processor blob_detection
```

The folder gets a copy of the settings, so both can be changed on their own. Each has its own instance of the processor.

## Try it

Signed in as editor, *Settings*, *Edit*, *Try it* compares other settings on the newest files of the folder. Claude can do
the same with new code before it is saved: see [Operations](operations.md#claude).

## Settings

```python
settings = (
    Setting("detector.min_area", 100.0, "Smallest blob, in square pixels", low=0),
    Setting("detector.method", "otsu", "How dark and light are separated", choices=("otsu", "simple")),
)
```

A setting has a name, a default, a meaning, and limits if there are any. A dot stands for a section of the file:
`detector.min_area` is `min_area` below `[detector]`. The type of the default is the type of the setting. Write 100.0
when fractions make sense. Mark a file or an address your code opens with `only_in_file=True`, so that it cannot be
changed in the dashboard. `at_most="detector.max_area"` says that a value must not be above another one, for a lowest and
a highest value that belong together.

The declaration is used everywhere: the dashboard shows it and lets editors change the values, and the pipeline does not
start when a file contains a name that does not exist, a wrong type, a value outside of the limits or values that
contradict each other. A processor that declares nothing gets its file as it is, and nothing is checked.

Settings are read when the pipeline starts. The page of the processor and the page *Pipeline* say when a file was changed
since.

## Measurements

```python
Measurement(0.87, AggregationType.STATS | AggregationType.HISTOGRAM, meta={"unit": "mm"})
```

The unit is shown with the value.

| Flag | Value | Result |
|---|---|---|
| `STATS` | Number | Count, mean, median, standard deviation, min, max, 95th percentile |
| `HISTOGRAM` | Number | Distribution |
| `RATE` | `bool` | Share, with a 95 % confidence interval (Wilson) |
| `TALLY` | Text or `bool` | Count per value |
| `SCATTER_ELLIPSE` | `{"x": number, "y": number}` | Points, with an outline at two standard deviations |
| `DENSITY_MAP` | `{"x": number, "y": number}` | Heat map |
| `RAW` | Anything | Stored, not summed up |

`OUTLIERS` can be set but has no effect yet. Leave a measurement out when it does not exist, for example a position
when nothing was found. A 0 would be counted as a measured 0.

## Files

```python
Artifact("overlay.png", "image/png", png_bytes)
```

The dashboard shows images, JSON, tables (`text/csv`), texts and WAV sound, and offers everything else as a download. If a file cannot be stored, the task
fails.

## Included

| Processor | Measures |
|---|---|
| `blob_detection` | Number, size and position of blobs |
| `edge_detection` | Density, number and direction of edges. 0 degrees is level, 45 rises to the right, 90 is upright |
| `contour_analysis` | Number, area and shape of light or dark objects |
| `histogram_analysis` | Brightness distribution: peaks, spread, range, balance of the colours |
| `image_quality` | Sharpness, brightness, contrast, noise, saturation |
| `table_check` | Missing values, rows, and whether columns of numbers hold numbers, in CSV files |
| `log_scan` | Errors per 1,000 lines of a log, and the most frequent ones |
| `vibration` | Level and main frequency of a sensor, from a CSV file with one row per sample |
| `sound_level` | Loudness, silence and length of WAV files |
| `analysis_probe` | Test values from the size of a file, one for every kind of measurement |
| `model_yolo_segmentation` | Objects, with YOLO; needs the pixi environment `ml` |
| `model_inference` | A placeholder for a model of your own. Its score means nothing |

A file that cannot be read fails the task, with the reason. What an image does not have, such as the position of a blob when there is none,
is left out.
