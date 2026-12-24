/** What did the processors measure? A list of metrics, and one metric in detail. */

import { failure, get } from "../api.js";
import { bars, heatmap, line, scatter, sparkline } from "../charts.js";
import { h } from "../dom.js";
import { UNKNOWN, axis, count, number, percent } from "../format.js";
import { INCOMPLETE, OLDER, block, breakable, choice, empty, figures, grouped, heading, link, loading, notice, processorLink, select } from "../parts.js";
import { address } from "../router.js";

const RANGES = [["60", "1 hour"], ["1440", "24 hours"], ["", "All"]];
const LATEST = 500;
const POINTS = 2000;

export const title = ({ metric }) => metric ?? "Metrics";

export function load({ metric, processor, version, range = "" }) {
  if (metric) {
    const query = { algorithm: processor, version, time_range: range };
    return { metric: get(`metrics/${encodeURIComponent(metric)}/data`, query) };
  }
  return { metrics: get("metrics", { refresh: "true", time_range: range }) };
}

export const render = ({ metric, metrics }, params) => (params.metric ? detail(metric, params) : list(metrics, params));

const ranges = (params) =>
  choice("Time range", RANGES, params.range ?? "", (range) => address("metrics", { ...params, range }));

function list(result, params) {
  const names = [...new Set((result?.data?.metrics ?? []).map((metric) => metric.processor_name))].sort();
  const filter = select("processor", "Processor", [["", "All processors"], ...names.map((name) => [name, name])], params.processor ?? "", (processor) => {
    location.hash = address("metrics", { ...params, processor });
  });
  const head = heading("Metrics", [filter, ranges(params)]);
  if (!result) return [head, loading()];
  if (!result.ok) return [head, notice(failure(result, "The metrics are"))];
  const { data } = result;
  const rows = data.metrics
    .filter((metric) => !params.processor || metric.processor_name === params.processor)
    .sort((a, b) => a.processor_name.localeCompare(b.processor_name) || a.metric_name.localeCompare(b.metric_name));
  const open = (metric) => ({
    metric: metric.metric_name,
    processor: metric.processor_name,
    version: metric.processor_version,
    range: params.range,
  });
  return [
    head,
    !data.complete && notice(INCOMPLETE),
    data.older_results && notice(OLDER),
    rows.length
      ? block(
          null,
          grouped(
            "Metrics",
            [
              { name: "Metric", cell: (metric) => link("metrics", open(metric), breakable(metric.metric_name)) },
              { name: "Mean over time", wide: true, cell: (metric) => sparkline(metric.trend, `Course of ${metric.metric_name}`) },
              { name: "Values", num: true, wide: true, cell: (metric) => count(metric.count) },
              { name: "Mean", num: true, cell: (metric) => number(metric.avg) },
              { name: "Min", num: true, wide: true, cell: (metric) => number(metric.min) },
              { name: "Max", num: true, wide: true, cell: (metric) => number(metric.max) },
            ],
            [...new Set(rows.map((metric) => metric.processor_name))].map((name) => ({ title: processorLink(name), rows: rows.filter((metric) => metric.processor_name === name) })),
          ),
        )
      : empty("No metrics in this period."),
  ];
}

function detail(result, params) {
  const parent = h("a", { href: address("metrics", { range: params.range }) }, "Metrics");
  const source = params.processor && h("span", { class: "key" }, processorLink(params.processor), " ", h("span", { class: "muted" }, params.version));
  const head = heading(breakable(params.metric), [source, ranges(params)], parent);
  if (!result) return [head, loading()];
  if (!result.ok) return [head, notice(failure(result, "The values are"))];
  const { data } = result;
  if (data.no_data) return [head, data.older_results && notice(OLDER), empty("No values in this period.")];
  return [
    head,
    data.complete === false && notice(INCOMPLETE),
    data.older_results && notice(OLDER),
    figures(
      [
        ["Values", count(data.count)],
        // Positions and categories have no mean, and yes or no has no median. Nothing is unknown there.
        ...spread(data).filter(([, value]) => value !== UNKNOWN),
      ],
    ),
    h("div", { class: "views" }, charts(data.artifacts).map(([name, chart]) => block(name, chart))),
  ];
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

function ellipseOutline({ center_x, center_y, semi_major, semi_minor, angle }) {
  const turn = (angle * Math.PI) / 180;
  return Array.from({ length: 65 }, (_, i) => {
    const t = (i / 64) * 2 * Math.PI;
    const [a, b] = [semi_major * Math.cos(t), semi_minor * Math.sin(t)];
    return [center_x + a * Math.cos(turn) - b * Math.sin(turn), center_y + a * Math.sin(turn) + b * Math.cos(turn)];
  });
}
