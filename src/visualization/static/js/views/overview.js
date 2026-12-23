/** How is the pipeline doing right now? */

import { get } from "../api.js";
import { lines } from "../charts.js";
import { h } from "../dom.js";
import { ago, clock, count, duration, percent, plural, shortId } from "../format.js";
import { MISSING, choice, empty, figures, heading, link, notice, table } from "../parts.js";
import { address } from "../router.js";

const RANGES = [["1h", "1 hour"], ["6h", "6 hours"], ["24h", "24 hours"]];
const RECENT = 8;

export const title = () => "Overview";

export async function load({ range = "1h" }) {
  const [stats, tasks] = await Promise.all([get("overview", { range }), get("tasks", { limit: RECENT })]);
  return { stats, tasks };
}

export function render({ stats, tasks }, { range = "1h" }) {
  const figure = stats.data ?? {};
  const reason = stats.ok ? MISSING[figure.reason] : "The dashboard server does not answer, so the figures are unknown.";
  return [
    heading("Overview", choice("Time range", RANGES, range, (value) => address("overview", { range: value }))),
    reason && notice(reason),
    figures([
      ["Completed", count(figure.completed)],
      ["Failed", count(figure.failed), figure.failed > 0 && "danger"],
      ["Success rate", percent(figure.success_rate)],
      ["Mean duration", duration(figure.duration_ms)],
    ]),
    figure.series?.length > 1 && h("section", null, h("h2", null, "Tasks per minute"), throughput(figure.series)),
    h("section", null, h("h2", null, "Latest results"), recent(tasks)),
  ];
}

function throughput(series) {
  const shown = [{ name: "completed", style: "first", values: series.map((point) => point.completed) }];
  if (series.some((point) => point.failed > 0)) {
    shown.push({ name: "failed", style: "failed", values: series.map((point) => point.failed) });
  }
  return lines({ label: "Tasks per minute", x: series.map((point) => point.time), xName: "Time", series: shown, formatX: clock });
}

function recent({ ok, data }) {
  if (!ok) return notice("The storage does not answer, so the latest results are unknown.");
  if (!data.tasks.length) return empty("No results yet. Put a file into one of the watched directories.");
  return table(
    "Latest results",
    [
      { name: "Task", cell: (task) => link("tasks", { task: task.task_id }, h("span", { class: "mono", title: task.task_id }, shortId(task.task_id))) },
      { name: "Processor", cell: (task) => task.processor_name },
      { name: "Artifacts", num: true, wide: true, cell: (task) => plural(task.artifacts.length, "file") },
      { name: "Finished", num: true, cell: (task) => ago(task.timestamp) },
    ],
    data.tasks,
  );
}
