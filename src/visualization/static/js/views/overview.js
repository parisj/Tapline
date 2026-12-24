/** How is the pipeline doing right now? Four figures, and one lane per processor. */

import { failure, get } from "../api.js";
import { count, duration, percent, worked } from "../format.js";
import { lanes } from "../lanes.js";
import { MISSING, choice, empty, figures, heading, loading, notice } from "../parts.js";
import { address } from "../router.js";

const RANGES = [["1h", "1 hour"], ["6h", "6 hours"], ["24h", "24 hours"]];
const SPOKEN = { "1h": "hour", "6h": "6 hours", "24h": "24 hours" };

export const title = () => "Overview";

export const load = ({ range = "1h" }) => ({ stats: get("overview", { range }), latest: get("tasks/latest") });

export function render({ stats, latest }, { range = "1h" }) {
  return [
    heading("Overview", choice("Time range", RANGES, range, (value) => address("overview", { range: value }))),
    stats ? pipeline(stats, latest, SPOKEN[range]) : loading(),
  ];
}

function pipeline(result, latest, period) {
  const stats = result.data ?? {};
  const { series = [], streams = {}, failures = {}, processors = [], step } = stats;
  const reason = result.ok ? MISSING[stats.reason] : failure(result, "The figures are");
  const partly = stats.available && ([stats.completed, stats.failed].includes(null) || series.some((point) => point.completed !== null && point.failed === null));
  return [
    reason && notice(reason),
    partly && notice("Some figures could not be read from Prometheus."),
    figures([
      [`Files in the last ${period}`, count(worked(stats))],
      ["Of these failed", count(stats.failed), stats.failed > 0 && "danger"],
      ["Success rate", percent(stats.success_rate)],
      ["Mean time per file", duration(stats.duration_ms)],
    ]),
    processors.length > 0 && lanes({ processors, series, streams, failures, step }, latest),
    latest?.ok && !latest.data.tasks.length && empty("No results yet. Put a file into one of the watched folders."),
  ];
}
