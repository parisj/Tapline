/** How is the pipeline doing right now? */

import { failure, get } from "../api.js";
import { lines } from "../charts.js";
import { h } from "../dom.js";
import { clock, count, duration, percent, plural, shortId } from "../format.js";
import { INCOMPLETE, MISSING, choice, empty, figures, heading, link, loading, notice, table, when } from "../parts.js";
import { address } from "../router.js";

const RANGES = [["1h", "1 hour"], ["6h", "6 hours"], ["24h", "24 hours"]];
const RECENT = 8;

export const title = () => "Overview";

export const load = ({ range = "1h" }) => ({
  stats: get("overview", { range }),
  tasks: get("tasks", { limit: RECENT }),
});

export function render({ stats, tasks }, { range = "1h" }) {
  return [
    heading("Overview", choice("Time range", RANGES, range, (value) => address("overview", { range: value }))),
    stats ? pipeline(stats) : loading(),
    h("section", null, h("h2", null, "Latest results"), tasks ? recent(tasks) : loading()),
  ];
}

function pipeline(result) {
  const stats = result.data ?? {};
  const reason = result.ok ? MISSING[stats.reason] : failure(result, "The figures are");
  return [
    reason && notice(reason),
    stats.available && [stats.completed, stats.failed].includes(null) && notice("Some figures could not be read from Prometheus."),
    figures([
      ["Completed", count(stats.completed)],
      ["Failed", count(stats.failed), stats.failed > 0 && "danger"],
      ["Success rate", percent(stats.success_rate)],
      ["Mean duration", duration(stats.duration_ms)],
    ]),
    stats.series?.length > 0 && h("section", null, h("h2", null, "Tasks per minute"), throughput(stats.series)),
  ];
}

function throughput(series) {
  const shown = [{ name: "completed", style: "first", values: series.map((point) => point.completed) }];
  if (series.some((point) => point.failed > 0)) {
    shown.push({ name: "failed", style: "failed", values: series.map((point) => point.failed) });
  }
  return lines({ label: "Tasks per minute", x: series.map((point) => point.time), xName: "Time", series: shown, formatX: clock });
}

function recent(result) {
  if (!result.ok) return notice(failure(result, "The latest results are"));
  const { tasks, complete } = result.data;
  if (!tasks.length) return empty("No results yet. Put a file into one of the watched directories.");
  return [!complete && notice(INCOMPLETE), latest(tasks)];
}

const latest = (tasks) =>
  table(
    "Latest results",
    [
      { name: "Task", cell: (task) => link("tasks", { task: task.task_id }, h("span", { class: "mono", title: task.task_id }, shortId(task.task_id))) },
      { name: "Processor", cell: (task) => task.processor_name },
      { name: "Artifacts", num: true, wide: true, cell: (task) => plural(task.artifacts.length, "file") },
      { name: "Finished", num: true, cell: (task) => when(task.timestamp) },
    ],
    tasks,
  );
