/** Which processor watches which directory, and how well does it work? */

import { failure, get } from "../api.js";
import { sparkline } from "../charts.js";
import { h } from "../dom.js";
import { count, duration, percent } from "../format.js";
import { choice, empty, heading, link, loading, notice, panel, processor as key, table } from "../parts.js";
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
  return [
    head,
    !data.available && notice("The pipeline has not reported in this period, so the results are unknown."),
    panel(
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
            name: "Tasks per minute",
            wide: true,
            cell: ({ name }) => h("span", { class: streamOf(name) }, sparkline(data.streams[name] ?? [], `Tasks of ${name}`)),
          },
          { name: "Completed", num: true, cell: ({ completed }) => count(completed) },
          { name: "Failed", num: true, cell: ({ failed }) => h("span", { class: failed > 0 && "danger" }, count(failed)) },
          { name: "Success", num: true, wide: true, cell: ({ success_rate }) => percent(success_rate) },
          { name: "Mean duration", num: true, wide: true, cell: ({ duration_ms }) => duration(duration_ms) },
        ],
        data.processors,
      ),
    ),
  ];
}
