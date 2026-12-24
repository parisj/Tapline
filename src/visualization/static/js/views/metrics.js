/** What did the processors measure? A list of metrics, and one metric in detail. */

import { failure, get } from "../api.js";
import { bars, course, heatmap, line, scatter } from "../charts.js";
import { h } from "../dom.js";
import { UNKNOWN, axis, count, number, percent, plural, timeAxis } from "../format.js";
import { INCOMPLETE, OLDER, block, breakable, empty, figures, heading, loading, notice, processorLink, select } from "../parts.js";
import { ALL, MINUTES, RANGES, rangeChoice } from "../range.js";
import { address } from "../router.js";

const EVERY = [...RANGES, [ALL, "All"]];
const LATEST = 500;
const POINTS = 2000;

export const title = ({ metric }) => metric ?? "Metrics";

export function load({ metric, processor, version, range }) {
  const minutes = MINUTES[range]; // none for all
  if (metric) {
    const query = { algorithm: processor, version, time_range: minutes };
    return { metric: get(`metrics/${encodeURIComponent(metric)}/data`, query) };
  }
  const metrics = get("metrics", { refresh: "true", time_range: minutes });
  return { metrics, details: metrics.then((answer) => drawings(answer, processor, minutes)) };
}

const keyOf = ({ metric_name: name, processor_name: processor, processor_version: version }) => JSON.stringify([processor, version, name]);

/** The list has all numbers. What is drawn from single values, such as positions, has to be asked for. */
async function drawings({ data }, processor, minutes) {
  const wanted = (data?.metrics ?? []).filter((metric) => !isNumeric(metric) && (!processor || metric.processor_name === processor));
  const answers = wanted.map(async (metric) => {
    const query = { algorithm: metric.processor_name, version: metric.processor_version, time_range: minutes };
    return [keyOf(metric), await get(`metrics/${encodeURIComponent(metric.metric_name)}/data`, query)];
  });
  return Object.fromEntries(await Promise.all(answers));
}

export const render = ({ metric, metrics, details }, params) => (params.metric ? detail(metric, params) : list(metrics, details, params));

const ranges = (params) => rangeChoice(params.range, (range) => address("metrics", { ...params, range }), EVERY);

function list(result, details, params) {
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
      ? h("div", { class: "panels" }, rows.map((metric) => panel(metric, open(metric), details?.[keyOf(metric)])))
      : empty("No metrics in this period."),
  ];
}

/** One metric with everything that belongs to it. The drawing depends on what the metric is. */
function panel(metric, params, more) {
  const { metric_name: name, processor_name: processor, count: all } = metric;
  return h(
    "section",
    { class: "panel", "aria-label": `${name} of ${processor}` },
    h("header", null, h("h2", null, h("a", { href: address("metrics", params) }, breakable(name))), h("span", { class: "muted" }, breakable(processor)), h("span", { class: "muted" }, plural(all, "value"))),
    isNumeric(metric) ? numeric(metric) : drawn(metric, more),
  );
}

const isNumeric = ({ avg }) => avg !== null && avg !== undefined;
const isRate = ({ aggregation_types: types }) => types.includes("RATE") && !types.includes("STATS");

function numeric(metric) {
  const { metric_name: name, processor_name: processor, trend: steps, avg, min, max } = metric;
  const latest = steps.findLast((step) => step.avg !== null)?.avg;
  const rate = isRate(metric);
  const show = rate ? percent : number;
  return [
    facts([["Latest", show(latest)], [rate ? "Yes, in total" : "Mean", show(avg)], ...(rate ? [] : [["Lowest", show(min)], ["Highest", show(max)]])]),
    steps.length > 1 &&
      course({
        label: `${name} of ${processor}`,
        steps: rate ? steps.map(({ time, avg: share }) => ({ time, avg: share, min: share, max: share })) : steps,
        formatX: timeAxis(steps.map(({ time }) => time)),
        formatY: rate ? percent : undefined,
      }),
  ];
}

/** What is no number: places as a map, categories with their shares. */
function drawn({ metric_name: name, processor_name: processor }, more) {
  if (!more) return loading();
  if (!more.ok) return notice(failure(more, "The values are"));
  const { ellipse, categories } = more.data.artifacts ?? {};
  if (categories) return shares(categories);
  if (!ellipse) return h("p", { class: "muted" }, "No drawing for this kind of value.");
  return [
    facts([["Centre", `${number(ellipse.center_x)}, ${number(ellipse.center_y)}`], ["Spread", `${number(ellipse.semi_major / 2)} by ${number(ellipse.semi_minor / 2)}`]]),
    scatter({ label: `${name} of ${processor}`, points: ellipse.points.slice(-LATEST), outline: ellipseOutline(ellipse), hasTable: false }),
  ];
}

const MOST_CATEGORIES = 7;

function shares(categories) {
  const sorted = Object.entries(categories).sort((a, b) => b[1] - a[1]);
  const total = sorted.reduce((sum, [, n]) => sum + n, 0);
  const rest = sorted.slice(MOST_CATEGORIES);
  const shown = [...sorted.slice(0, MOST_CATEGORIES), ...(rest.length ? [[`${rest.length} others`, rest.reduce((sum, [, n]) => sum + n, 0)]] : [])];
  return h(
    "dl",
    { class: "shares" },
    shown.map(([name, n]) =>
      h("div", null, h("dt", null, breakable(name)), h("dd", null, percent(n / total)), h("dd", { class: "muted" }, count(n)), h("progress", { max: total, value: n, "aria-hidden": "true" })),
    ),
  );
}

const facts = (rows) => h("dl", { class: "readout" }, rows.map(([name, value]) => h("div", null, h("dt", null, name), h("dd", null, value))));

function detail(result, params) {
  const parent = h("a", { href: address("metrics", { range: params.range, file: params.file }) }, "Metrics");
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
