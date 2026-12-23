/** How is the pipeline doing right now? */

import { artifactPath, failure, get } from "../api.js";
import { columns } from "../charts.js";
import { h } from "../dom.js";
import { clock, count, duration, percent, plural, shortId, worked } from "../format.js";
import { folders } from "../folders.js";
import { INCOMPLETE, MISSING, block, choice, empty, figures, heading, link, loading, notice, processor, table, when } from "../parts.js";
import { address } from "../router.js";
import { streamOf } from "../streams.js";

const RANGES = [["1h", "1 hour"], ["6h", "6 hours"], ["24h", "24 hours"]];
const LISTED = 10;
const SEARCHED = 100; // enough to find the latest result of every processor

export const title = () => "Overview";

export const load = ({ range = "1h" }) => ({
  stats: get("overview", { range }),
  tasks: get("tasks", { limit: SEARCHED }),
});

export function render({ stats, tasks }, { range = "1h" }) {
  return [
    heading("Overview", choice("Time range", RANGES, range, (value) => address("overview", { range: value }))),
    stats ? pipeline(stats, tasks) : loading(),
    block("Recent tasks", tasks ? recent(tasks) : loading()),
  ];
}

function pipeline(result, tasks) {
  const stats = result.data ?? {};
  const { series = [], streams = {}, failures = {}, processors = [], step } = stats;
  const reason = result.ok ? MISSING[stats.reason] : failure(result, "The figures are");
  const partly = stats.available && ([stats.completed, stats.failed].includes(null) || series.some((point) => point.completed !== null && point.failed === null));
  return [
    reason && notice(reason),
    partly && notice("Some figures could not be read from Prometheus."),
    figures([
      ["Files", count(worked(stats))],
      ["Failed", count(stats.failed), stats.failed > 0 && "danger"],
      ["Success rate", percent(stats.success_rate)],
      ["Time per file", duration(stats.duration_ms)],
    ]),
    processors.length > 0 && folders({ processors, series, streams, failures, step }, latestOf(tasks)),
    series.length > 0 && block("All files per minute", throughput(series, streams, processors)),
  ];
}

function throughput(series, streams, processors) {
  const working = processors
    .filter(({ name }) => streams[name]?.some((value) => value > 0))
    .map(({ name }) => ({ name, stream: streamOf(name), values: streams[name] }));
  const completed = working.length ? working : [{ name: "completed", stream: "stream-other", values: series.map((point) => point.completed) }];
  const failed = series.map((point) => point.failed);
  // Unknown failures are said above the chart. They must not empty every column, and must not be drawn as 0 either.
  const known = failed.some((value) => value !== null) ? [{ name: "failed", stream: "lost", values: failed }] : [];
  return columns({
    label: "All files per minute",
    x: series.map((point) => point.time),
    xName: "Time",
    series: [...completed, ...known],
    formatX: clock,
  });
}

/** undefined while loading, null when it cannot be read */
function latestOf(tasks) {
  if (!tasks) return undefined;
  if (!tasks.ok) return null;
  const latest = new Map();
  for (const task of tasks.data.tasks) if (!latest.has(task.processor_name)) latest.set(task.processor_name, task);
  return latest;
}

function recent(result) {
  if (!result.ok) return notice(failure(result, "The recent tasks are"));
  const { tasks, complete } = result.data;
  if (!tasks.length) return [!complete && notice(INCOMPLETE), empty("No results yet. Put a file into one of the watched directories.")];
  return [
    !complete && notice(INCOMPLETE),
    table(
      "Recent tasks",
      [
        { name: "Result", wide: true, cell: preview },
        { name: "Task", cell: (task) => link("tasks", { task: task.task_id }, h("span", { class: "mono", title: task.task_id }, shortId(task.task_id))) },
        { name: "Processor", cell: (task) => processor(task.processor_name) },
        { name: "Files", num: true, wide: true, cell: (task) => plural(task.artifacts.length, "file") },
        { name: "Finished", num: true, cell: (task) => when(task.timestamp) },
      ],
      tasks.slice(0, LISTED),
    ),
  ];
}

function preview(task) {
  const image = task.artifacts.find(({ mime }) => mime?.startsWith("image/"));
  return image
    ? h("img", { class: "thumb", src: `/api/thumbnail/${artifactPath(image)}`, alt: "", width: 44, height: 30, loading: "lazy" })
    : h("span", { class: "thumb file", "aria-hidden": "true" }, task.artifacts[0]?.name.split(".").at(-1) ?? "");
}
