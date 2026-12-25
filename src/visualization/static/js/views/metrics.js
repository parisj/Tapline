/** What did the processors measure? A list of metrics, and one metric in detail. */

import { failure, get } from "../api.js";
import { bars, heatmap, line, scatter } from "../charts.js";
import { comparison } from "../compare.js";
import { h } from "../dom.js";
import { UNKNOWN, axis, count, number, percent, words } from "../format.js";
import { drawings, ellipseOutline, keyOf, panel } from "../measured.js";
import { INCOMPLETE, OLDER, block, empty, figures, heading, loading, notice, processorLink, select } from "../parts.js";
import { ALL, MINUTES, RANGES, rangeChoice } from "../range.js";
import { address } from "../router.js";

const EVERY = [...RANGES, [ALL, "All"]];
const LATEST = 500;
const POINTS = 2000;

export const title = ({ metric }) => (metric ? words(metric) : "Metrics");

export function load({ metric, processor, version, range }) {
  const minutes = MINUTES[range]; // none for all
  if (metric) {
    const query = { algorithm: processor, version, time_range: minutes };
    return { metric: get(`metrics/${encodeURIComponent(metric)}/data`, query), stations: get("comparison", { metric, time_range: minutes }), facility: get("stations", { range: range === ALL ? "24h" : range }) };
  }
  const metrics = get("metrics", { refresh: "true", time_range: minutes });
  return { metrics, details: metrics.then((answer) => drawings(answer, minutes, (metric) => !processor || metric.processor_name === processor)) };
}

export const render = ({ metric, metrics, details, stations, facility }, params) => (params.metric ? detail(metric, stations, facility, params) : list(metrics, details, params));

const ranges = (params) => rangeChoice(params.range, (range) => address("metrics", { ...params, range }), EVERY);

function list(result, details, params) {
  const names = [...new Set((result?.data?.metrics ?? []).map((metric) => metric.processor_name))].sort();
  const filter = select("processor", "Processor", [["", "All processors"], ...names.map((name) => [name, words(name)])], params.processor ?? "", (processor) => {
    location.hash = address("metrics", { ...params, processor });
  });
  const head = heading("Metrics", [filter, ranges(params)]);
  if (!result) return [head, loading()];
  if (!result.ok) return [head, notice(failure(result, "The metrics are"))];
  const { data } = result;
  const rows = data.metrics
    .filter((metric) => !params.processor || metric.processor_name === params.processor)
    .sort((a, b) => a.processor_name.localeCompare(b.processor_name) || a.metric_name.localeCompare(b.metric_name));
  return [
    head,
    !data.complete && notice(INCOMPLETE),
    data.older_results && notice(OLDER),
    rows.length
      ? h("div", { class: "panels" }, rows.map((metric) => panel(metric, params.range, details?.[keyOf(metric)])))
      : empty("No metrics in this period."),
  ];
}

function detail(result, stations, facility, params) {
  const parent = h("a", { href: address("metrics", { range: params.range, file: params.file }) }, "Metrics");
  const source = params.processor && [processorLink(params.processor), " ", params.version];
  const head = heading(words(params.metric), ranges(params), parent, null, source);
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
    byStation(stations, facility, params),
    h("div", { class: "views" }, charts(data.artifacts).map(([name, chart]) => block(name, chart))),
  ];
}

/** The stations next to each other, also those of other processors that measure the same. */
function byStation(result, facility, params) {
  if (!result) return block("Stations", loading());
  if (!result.ok) return block("Stations", notice(failure(result, "The values of the stations are")));
  const { groups } = result.data;
  const own = (group) => group.processor_name === params.processor && group.processor_version === params.version;
  const sorted = [...groups].sort((a, b) => own(b) - own(a));
  const found = comparison(sorted, new Map((facility?.data?.stations ?? []).map((station) => [station.key, station])), params);
  if (found) return block("Stations", found);
  return groups.length > 0 && block("Stations", h("p", { class: "muted" }, "These values were stored before stations were recorded."));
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
