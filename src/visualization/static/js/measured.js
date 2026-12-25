/** What processors measured, as it is shown on every page: the one that stands for a processor, and a panel for each. */

import { failure, get } from "./api.js";
import { course, scatter } from "./charts.js";
import { distance } from "./compare.js";
import { h } from "./dom.js";
import { number, percent, plural, timeAxis, words } from "./format.js";
import { loading, notice } from "./parts.js";
import { address } from "./router.js";
import { shares } from "./shares.js";

const LATEST = 500;

export const keyOf = ({ metric_name: name, processor_name: processor, processor_version: version }) => JSON.stringify([processor, version, name]);

export const isNumeric = ({ avg }) => avg !== null && avg !== undefined;
export const isRate = ({ aggregation_types: types }) => types.includes("RATE") && !types.includes("STATS");
const isTally = ({ aggregation_types: types }) => types.includes("TALLY");

export const show = (metric) => (isRate(metric) ? percent : number);

/** A share has no range: lowest and highest would always be 0 and 1. */
export const stepsOf = (metric) => (isRate(metric) ? metric.trend.map(({ time, avg }) => ({ time, avg, min: avg, max: avg })) : metric.trend);

/** The metric that stands for a processor where there is room for one: a number, otherwise a share, otherwise categories. */
export function leading(metrics, processor) {
  const rank = (metric) => (isNumeric(metric) ? (isRate(metric) ? 1 : 0) : isTally(metric) ? 2 : 3);
  return metrics.filter((metric) => metric.processor_name === processor && rank(metric) < 3).sort((a, b) => rank(a) - rank(b) || a.metric_name.localeCompare(b.metric_name))[0];
}

/** The list has all numbers. What is drawn from single values, such as positions, has to be asked for. */
export async function drawings({ data }, minutes, isWanted = () => true) {
  const wanted = (data?.metrics ?? []).filter((metric) => !isNumeric(metric) && isWanted(metric));
  const answers = wanted.map(async (metric) => {
    const query = { algorithm: metric.processor_name, version: metric.processor_version, time_range: minutes };
    return [keyOf(metric), await get(`metrics/${encodeURIComponent(metric.metric_name)}/data`, query)];
  });
  return Object.fromEntries(await Promise.all(answers));
}

export const addressOf = (metric, range) => address("metrics", { metric: metric.metric_name, processor: metric.processor_name, version: metric.processor_version, range });

export const newestOf = (steps) => steps.findLast((step) => step.avg !== null);

/** One metric with everything that belongs to it. The drawing depends on what the metric is. */
export function panel(metric, range, more, hasProcessor = true) {
  const { metric_name: name, processor_name: processor, count: all } = metric;
  return h(
    "section",
    { class: "panel", "aria-label": `${words(name)} of ${words(processor)}` },
    h("header", null, h("h2", null, h("a", { href: addressOf(metric, range), title: name }, words(name))), hasProcessor && h("span", { class: "muted" }, words(processor)), h("span", { class: "muted" }, plural(all, "value"))),
    isNumeric(metric) ? numeric(metric) : drawn(metric, more),
  );
}

/** The same for one station, with its distance to the middle of all stations that are measured in the same way. */
export function stationPanel(group, one, range) {
  const metric = { ...group, count: one.count, avg: one.mean, min: one.min, max: one.max, trend: one.trend };
  const name = words(group.metric_name);
  const others = group.stations.length - 1;
  return h(
    "section",
    { class: "panel", "aria-label": name },
    h("header", null, h("h2", null, h("a", { href: address("metrics", { metric: group.metric_name, processor: group.processor_name, version: group.processor_version, station: one.station, range }) }, name)), h("span", { class: "muted" }, plural(one.count, "value"))),
    isNumeric(metric) ? numeric(metric, others > 0 && distance(one.mean, group.middle), one.differs) : Object.keys(one.tally).length ? shares(one.tally) : h("p", { class: "muted" }, "Places are only drawn for all stations together."),
  );
}

function numeric(metric, away, differs) {
  const { metric_name: name, processor_name: processor, avg, min, max } = metric;
  const steps = stepsOf(metric);
  const rate = isRate(metric);
  const text = show(metric);
  return [
    facts([["Latest", text(newestOf(steps)?.avg)], [rate ? "Yes, in total" : "Mean", text(avg)], ...(rate ? [] : [["Lowest", text(min)], ["Highest", text(max)]]), ...(away ? [["To the median of all", h("span", { class: differs && "needs" }, away)]] : [])]),
    steps.length > 1 &&
      course({
        label: `${words(name)} of ${words(processor)}`,
        steps,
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
    scatter({ label: `${words(name)} of ${words(processor)}`, points: ellipse.points.slice(-LATEST), outline: ellipseOutline(ellipse), hasTable: false }),
  ];
}

const facts = (rows) => h("dl", { class: "readout" }, rows.map(([name, value]) => h("div", null, h("dt", null, name), h("dd", null, value))));

export function ellipseOutline({ center_x, center_y, semi_major, semi_minor, angle }) {
  const turn = (angle * Math.PI) / 180;
  return Array.from({ length: 65 }, (_, i) => {
    const t = (i / 64) * 2 * Math.PI;
    const [a, b] = [semi_major * Math.cos(t), semi_minor * Math.sin(t)];
    return [center_x + a * Math.cos(turn) - b * Math.sin(turn), center_y + a * Math.sin(turn) + b * Math.cos(turn)];
  });
}
