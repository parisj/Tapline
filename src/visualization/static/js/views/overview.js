/** How is the pipeline doing right now? */

import { artifactPath, failure, get } from "../api.js";
import { stacked } from "../charts.js";
import { h, svg } from "../dom.js";
import { clock, count, duration, percent } from "../format.js";
import { INCOMPLETE, MISSING, choice, empty, figures, heading, loading, notice, panel, processor, when } from "../parts.js";
import { river } from "../river.js";
import { address } from "../router.js";
import { streamOf } from "../streams.js";

const RANGES = [["1h", "1 hour"], ["6h", "6 hours"], ["24h", "24 hours"]];
const MINUTES = { "1h": 60, "6h": 360, "24h": 1440 };
const RECENT = 12;

export const title = () => "Overview";

export const load = ({ range = "1h" }) => ({
  stats: get("overview", { range }),
  tasks: get("tasks", { limit: RECENT }),
});

export function render({ stats, tasks }, { range = "1h" }) {
  return [
    heading("Overview", choice("Time range", RANGES, range, (value) => address("overview", { range: value }))),
    stats ? pipeline(stats, MINUTES[range]) : panel(null, loading()),
    panel("Latest results", tasks ? recent(tasks) : loading()),
  ];
}

function pipeline(result, minutes) {
  const stats = result.data ?? {};
  const { series = [], processors = [] } = stats;
  const reason = result.ok ? MISSING[stats.reason] : failure(result, "The figures are");
  const partly = stats.available && ([stats.completed, stats.failed].includes(null) || series.some((point) => point.completed !== null && point.failed === null));
  return [
    reason && notice(reason),
    partly && notice("Some figures could not be read from Prometheus."),
    h(
      "section",
      { class: "panel flow" },
      processors.length > 0 && river(processors, minutes),
      figures([
        ["Completed", count(stats.completed)],
        ["Failed", count(stats.failed), stats.failed > 0 && "danger"],
        ["Success rate", percent(stats.success_rate)],
        ["Mean duration", duration(stats.duration_ms)],
      ]),
    ),
    series.length > 0 && panel("Tasks per minute", throughput(stats)),
  ];
}

function throughput({ series, streams, processors }) {
  const layers = processors
    .filter(({ name }) => streams[name]?.some((value) => value > 0))
    .map(({ name }) => ({ name, stream: streamOf(name), values: streams[name] }));
  const failed = { name: "failed", stream: "lost", values: series.map((point) => (point.completed === null ? null : (point.failed ?? 0))) };
  return stacked({
    label: "Tasks per minute",
    x: series.map((point) => point.time),
    xName: "Time",
    series: [...(layers.length ? layers : [{ name: "completed", stream: "stream-other", values: series.map((point) => point.completed) }]), failed],
    formatX: clock,
  });
}

function recent(result) {
  if (!result.ok) return notice(failure(result, "The latest results are"));
  const { tasks, complete } = result.data;
  return [
    !complete && notice(INCOMPLETE),
    tasks.length
      ? h("ul", { class: "tiles" }, tasks.map(tile))
      : empty("No results yet. Put a file into one of the watched directories."),
  ];
}

function tile(task) {
  const image = task.artifacts.find(({ mime }) => mime?.startsWith("image/"));
  return h(
    "li",
    null,
    h(
      "a",
      { class: `tile ${streamOf(task.processor_name)}`, href: address("tasks", { task: task.task_id, file: image?.key }) },
      image ? h("img", { src: `/api/thumbnail/${artifactPath(image)}`, alt: "", loading: "lazy" }) : ripples(task.task_id),
      processor(task.processor_name),
      h("span", { class: "small muted" }, when(task.timestamp)),
    ),
  );
}

/** Stands in for a picture where a task stored none: a few currents, different for each task. */
function ripples(id) {
  const seed = (i) => Number.parseInt(id.slice(i * 2, i * 2 + 2), 16) || 0;
  const wave = (i) => {
    const y = 22 + i * 19;
    const swing = 6 + (seed(i) % 14);
    return `M-4 ${y}C36 ${y - swing} 52 ${y + swing} 84 ${y}S136 ${y - swing} 168 ${y}`;
  };
  return svg(
    "svg",
    { class: "ripples", viewBox: "0 0 160 100", preserveAspectRatio: "xMidYMid slice", "aria-hidden": "true" },
    [0, 1, 2, 3].map((i) => svg("path", { d: wave(i), "stroke-width": 3 + (seed(i + 4) % 9) })),
  );
}
