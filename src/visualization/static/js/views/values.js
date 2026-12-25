/** All values of one metric: how they are spread, and the folders next to each other on one scale. */

import { failure } from "../api.js";
import { bars, heatmap, line, scatter } from "../charts.js";
import { comparison } from "../compare.js";
import { h } from "../dom.js";
import { UNKNOWN, axis, count, number, percent } from "../format.js";
import { ellipseOutline } from "../measured.js";
import { INCOMPLETE, OLDER, block, empty, figures, loading, notice } from "../parts.js";

const LATEST = 500;
const POINTS = 2000;

export function valuesOf({ metric: result, compared }, params, folders) {
  if (!result) return loading();
  if (!result.ok) return notice(failure(result, "The values are"));
  const { data } = result;
  if (data.no_data) return [data.older_results && notice(OLDER), empty("No values in this period.")];
  return [
    data.complete === false && notice(INCOMPLETE),
    data.older_results && notice(OLDER),
    figures([
      ["Values", count(data.count)],
      // Positions and categories have no mean, and yes or no has no median. Nothing is unknown there.
      ...spread(data).filter(([, value]) => value !== UNKNOWN),
    ]),
    sideBySide(compared, folders, params),
    h("div", { class: "views" }, charts(data.artifacts).map(([name, chart]) => block(name, chart))),
  ];
}

/** The folders next to each other, also those of other processors that measure the same. */
function sideBySide(result, folders, params) {
  if (!result) return block("Side by side", loading());
  if (!result.ok) return block("Side by side", notice(failure(result, "The values of the folders are")));
  const { groups } = result.data;
  const own = (group) => group.processor_name === params.processor;
  const found = comparison([...groups].sort((a, b) => own(b) - own(a)), folders, params);
  return found && block("Side by side", found);
}

const spread = (data) => [
  ["Mean", number(data.avg)],
  ["Median", number(data.median)],
  ["Std. deviation", number(data.std)],
  ["95th percentile", number(data.p95)],
  ["Min", number(data.min)],
  ["Max", number(data.max)],
];

/** Draws what the metric recorded. One metric can carry several views of the same values. */
function charts({ rate, categories, histogram, ellipse, contour, values = [] }) {
  const found = [];
  if (rate) {
    found.push([
      "Rate",
      figures(
        [
          ["Yes", percent(rate.value)],
          ["95 % confidence", `${percent(rate.ci_lower)} to ${percent(rate.ci_upper)}`],
          ["Of", count(rate.n)],
        ],
      ),
    ]);
  }
  if (categories) {
    const sorted = Object.entries(categories).sort((a, b) => b[1] - a[1]);
    found.push(["Categories", bars({ label: "Categories", xName: "Category", labels: sorted.map(([name]) => name), values: sorted.map(([, n]) => n) })]);
  }
  if (histogram) {
    const middles = histogram.counts.map((_, i) => (histogram.bin_edges[i] + histogram.bin_edges[i + 1]) / 2);
    found.push(["Distribution", bars({ label: "Distribution", xName: "Value", labels: middles, values: histogram.counts, formatX: middles.length > 1 ? axis(middles) : number })]);
  }
  if (ellipse) {
    const points = ellipse.points.slice(-POINTS);
    const name = points.length < ellipse.points.length ? `Latest ${count(POINTS)} of ${count(ellipse.points.length)} positions` : "Positions";
    found.push([name, scatter({ label: name, points, outline: ellipseOutline(ellipse), note: "The outline marks two standard deviations." })]);
  }
  if (contour) {
    found.push(["Density", heatmap({ label: "Density", rows: contour.density, x: contour.x_edges, y: contour.y_edges })]);
  }
  const numbers = values.filter((value) => typeof value === "number" && Number.isFinite(value));
  if (numbers.length > 1 && numbers.length === values.length) {
    const latest = numbers.slice(-LATEST);
    const name = latest.length < numbers.length ? `Latest ${count(LATEST)} of ${count(numbers.length)} values` : "Values in order";
    const first = numbers.length - latest.length + 1;
    found.push([
      name,
      line({ label: name, x: latest.map((_, i) => first + i), xName: "Number", formatX: count, values: latest }),
    ]);
  }
  return found;
}

