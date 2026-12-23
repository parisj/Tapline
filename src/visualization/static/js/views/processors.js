/** Which processor watches which directory, and how well does it work? */

import { get } from "../api.js";
import { h } from "../dom.js";
import { count, duration, percent } from "../format.js";
import { choice, empty, heading, link, notice, table } from "../parts.js";
import { address } from "../router.js";

const RANGES = [["1h", "1 hour"], ["6h", "6 hours"], ["24h", "24 hours"]];

export const title = () => "Processors";

export const load = ({ range = "24h" }) => get("pipeline/processors", { range });

export function render({ ok, data }, { range = "24h" }) {
  const head = heading("Processors", choice("Time range", RANGES, range, (value) => address("processors", { range: value })));
  if (!ok) return [head, notice("The dashboard server does not answer.")];
  if (!data.processors.length) return [head, empty("No processor is configured. Add a route in src/config/routes.toml.")];
  return [
    head,
    !data.available && notice("The pipeline has not reported in this period, so the results are unknown."),
    h(
      "section",
      null,
      table(
        "Processors",
        [
          {
            name: "Processor",
            cell: ({ name, version }) => [link("tasks", { processor: name }, name), h("div", { class: "small muted" }, version)],
          },
          {
            name: "Watches",
            wide: true,
            cell: ({ directories }) => h("ul", null, directories.map(({ path }) => h("li", { class: "mono" }, path))),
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
