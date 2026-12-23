# Processors

A processor is a Python class that gets the bytes of one file and returns measurements and files. The
[README](../README.md#write-a-processor) shows a complete one.

## The contract

```python
class Processor:
    name: str
    version: str

    def initialize(self, settings) -> None: ...            # once per directory, before the first file
    def run(self, image_bytes, settings) -> ProcessorResult: ...
```

- `initialize` loads models and prepares what every file needs.
- `run` computes. It does not write files, open connections or start threads. Several workers may call it at the same
  time on the same instance, so it must not change the instance.
- An exception fails the task and is shown with its type. Raise one when the input cannot be used.
- Name and version identify results. Raise the version when the results change.

## Register and route

1. Put the class into `src/algorithms/` and register it in `src/algorithms/registry.py`.
2. Add the directory to `[directories]` in `src/config/pipeline.toml`.
3. Send the directory to the processor in `src/config/routes.toml`.
4. Put its settings into `src/config/algorithms/`.

Two directories can use the same processor with different settings. Each gets an instance of its own.

## Measurements

```python
Measurement(0.87, AggregationType.STATS | AggregationType.HISTOGRAM, meta={"unit": "mm"})
```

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

The dashboard shows images and JSON and offers everything else as a download. If a file cannot be stored, the task
fails.

## Included

| Processor | Measures |
|---|---|
| `blob_detection` | Number, size and position of blobs |
| `edge_detection` | Density and direction of edges |
| `contour_analysis` | Number and shape of contours |
| `histogram_analysis` | Brightness distribution |
| `image_quality` | Sharpness, brightness, contrast |
| `analysis_probe` | Basic facts of an image |
| `model_yolo_segmentation` | Objects, with YOLO; needs the pixi environment `ml` |
| `model_inference` | A placeholder for a model of your own. Its score means nothing |
