/** Which processor watches which directory, and how well does it work? */

import { failure, get } from "../api.js";
import { activity, activityHeading, filesPerStep, highest } from "../activity.js";
import { h } from "../dom.js";
import { count, duration, percent, worked } from "../format.js";
import { block, choice, empty, heading, link, loading, notice, processor as key, table } from "../parts.js";
import { address } from "../router.js";
import { streamOf } from "../streams.js";

const RANGES = [["1h", "1 hour"], ["6h", "6 hours"], ["24h", "24 hours"]];

export const title = () => "Processors";

export const load = ({ range = "24h" }) => ({ processors: get("overview", { range }) });

export function render({ processors: result }, { range = "24h" }) {
  const head = heading("Processors", choice("Time range", RANGES, range, (value) => address("processors", { range: value })));
  if (!result) return [head, loading()];
  if (!result.ok) return [head, notice(failure(result, "The processors are"))];
  const { data } = result;
  if (!data.processors.length) return [head, empty("No processor is configured. Add a route in src/config/routes.toml.")];
  const times = data.series.map((point) => point.time);
  const idle = data.series.map((point) => (point.completed === null ? null : 0));
  const steps = new Map(data.processors.map(({ name }) => [name, filesPerStep(data.streams[name] ?? idle, data.failures[name], data.step)]));
  const top = highest([...steps.values()]);
  return [
    head,
    !data.available && notice("The pipeline has not reported in this period, so the results are unknown."),
    block(
      null,
      table(
        "Processors",
        [
          {
            name: "Processor",
            cell: ({ name, versions }) => [link("tasks", { processor: name }, key(name)), h("div", { class: "small muted under" }, versions.join(", "))],
          },
          {
            name: "Watches",
            wide: true,
            cell: ({ directories }) => h("ul", null, directories.map(({ path }) => h("li", { class: "mono" }, path))),
          },
          {
            name: times.length ? activityHeading(times, data.step, top) : "Files over time",
            wide: true,
            style: "when",
            cell: ({ name }) => times.length > 0 && h("span", { class: streamOf(name) }, activity(steps.get(name), { times, seconds: data.step, top, label: name })),
          },
          { name: "Files", num: true, cell: (row) => count(worked(row)) },
          { name: "Failed", num: true, cell: ({ failed }) => h("span", { class: failed > 0 && "danger" }, count(failed)) },
          { name: "Success", num: true, wide: true, cell: ({ success_rate }) => percent(success_rate) },
          { name: "Time per file", num: true, wide: true, cell: ({ duration_ms }) => duration(duration_ms) },
        ],
        data.processors,
      ),
    ),
  ];
}
