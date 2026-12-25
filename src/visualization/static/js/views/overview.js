/** How is the pipeline doing right now? Four figures, and one lane per processor. */

import { failure, get } from "../api.js";
import { h } from "../dom.js";
import { count, duration, percent, worked } from "../format.js";
import { lanes } from "../lanes.js";
import { MISSING, empty, figures, heading, loading, notice } from "../parts.js";
import { SPOKEN, rangeChoice } from "../range.js";
import { address } from "../router.js";

export const title = () => "Overview";

export const load = ({ range }) => ({ stats: get("overview", { range }), newest: get("files/latest"), stored: get("tasks/latest") });

export function render({ stats, newest, stored }, params) {
  const { range, file } = params;
  return [
    heading("Overview", rangeChoice(range, (value) => address("overview", { range: value, file }))),
    stats ? pipeline(stats, { newest, stored }, SPOKEN[range], params) : loading(),
  ];
}

function pipeline(result, latest, period, params) {
  const stats = result.data ?? {};
  const { series = [], streams = {}, failures = {}, processors = [], step } = stats;
  const reason = result.ok ? MISSING[stats.reason] : failure(result, "The figures are");
  const partly = stats.available && ([stats.completed, stats.failed].includes(null) || series.some((point) => point.completed !== null && point.failed === null));
  return [
    reason && notice(reason),
    partly && notice("Some figures could not be read from Prometheus."),
    figures([
      [`Files in the last ${period}`, count(worked(stats))],
      ["Of these failed", stats.failed > 0 ? h("a", { href: address("files", { state: "failed" }) }, count(stats.failed)) : count(stats.failed), stats.failed > 0 && "danger"],
      ["Success rate", percent(stats.success_rate)],
      ["Mean time per file", duration(stats.duration_ms)],
    ]),
    processors.length > 0 && lanes({ processors, series, streams, failures, step }, latest, params),
    latest.newest?.ok && latest.stored?.ok && !latest.newest.data.files.length && !latest.stored.data.tasks.length && empty("No results yet. Put a file into one of the watched folders."),
  ];
}
