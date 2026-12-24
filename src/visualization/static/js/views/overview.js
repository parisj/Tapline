/** Is everything all right, and what do the processors measure? One line per processor. */

import { failure, get } from "../api.js";
import { h } from "../dom.js";
import { plural, worked } from "../format.js";
import { lanes } from "../lanes.js";
import { drawings, keyOf, leading } from "../measured.js";
import { MISSING, empty, heading, loading, notice } from "../parts.js";
import { MINUTES, rangeChoice } from "../range.js";
import { address } from "../router.js";

export const title = () => "Overview";

export function load({ range }) {
  const metrics = get("metrics", { refresh: "true", time_range: MINUTES[range] });
  const isShown = (answer) => (metric) => keyOf(leading(answer.data.metrics, metric.processor_name) ?? metric) === keyOf(metric);
  return {
    stats: get("overview", { range }),
    newest: get("files/latest"),
    stored: get("tasks/latest"),
    metrics,
    details: metrics.then((answer) => drawings(answer, MINUTES[range], isShown(answer))),
  };
}

export function render({ stats, metrics, details, newest, stored }, params) {
  const { range, file } = params;
  const ranges = rangeChoice(range, (value) => address("overview", { range: value, file }));
  if (!stats) return [heading("Overview", ranges), loading()];
  return [heading(...summary(stats.data ?? {}, ranges)), pipeline(stats, { newest, stored }, { metrics, details }, params)];
}

/** What there is to say first. Unknown failures are not none. */
function summary({ failed, processors = [], ...stats }, ranges) {
  const files = worked({ failed, ...stats });
  if (files === null) return ["Overview", ranges];
  const said = failed > 0 ? h("a", { class: "danger", href: address("files", { state: "failed" }) }, `${plural(failed, "file")} failed`) : files ? "Nothing failed" : "No files";
  const around = [plural(files, "file"), h("span", { class: "roomy" }, `, ${plural(processors.length, "processor")}`)];
  return [said, ranges, null, null, around];
}

function pipeline(result, latest, measured, params) {
  const stats = result.data ?? {};
  const { series = [], processors = [] } = stats;
  const reason = result.ok ? MISSING[stats.reason] : failure(result, "The figures are");
  const partly = stats.available && ([stats.completed, stats.failed].includes(null) || series.some((point) => point.completed !== null && point.failed === null));
  const { newest, stored } = latest;
  return [
    reason && notice(reason),
    partly && notice("Some figures could not be read from Prometheus."),
    processors.length > 0 && lanes(stats, latest, measured, params),
    newest?.ok && stored?.ok && !newest.data.files.length && !stored.data.tasks.length && empty("No results yet. Put a file into one of the watched folders."),
  ];
}
