/** The overview as a river: every processor is a stream, all streams run into one line, and failures branch off. */

import { h, svg } from "./dom.js";
import { UNKNOWN, count } from "./format.js";
import { address } from "./router.js";
import { streamOf } from "./streams.js";

const LABEL = 24; // room for a name above its stream
const GAP = 14;
const TRUNK = 136;
const IDLE = 2;
const THINNEST = 5;
const FAILED_GAP = 40;

/**
 * Where everything runs. streams: [{ name, completed, failed }], in the order they are drawn.
 * Widths share one scale, so a stream twice as wide did twice as many tasks.
 */
export function plan(streams, width) {
  const done = ({ completed, failed }) => (completed ?? 0) + (failed ?? 0);
  const total = streams.reduce((sum, stream) => sum + done(stream), 0);
  const failed = streams.reduce((sum, stream) => sum + (stream.failed ?? 0), 0);
  const thickness = (tasks) => (tasks > 0 ? Math.max(THINNEST, (tasks / total) * TRUNK) : IDLE);
  const widths = streams.map((stream) => thickness(done(stream)));
  const trunk = widths.reduce((sum, value) => sum + value, 0);

  const sources = widths.reduce((sum, value) => sum + LABEL + value + GAP, 0);
  const height = Math.max(sources, trunk + LABEL + (failed ? FAILED_GAP * 2 : 0)) + GAP;
  const lead = Math.min(width * 0.5, 200); // straight for as long as the name above it
  const join = Math.max(width * 0.55, lead + (width - lead) * 0.5);
  const top = (height - trunk - (failed ? FAILED_GAP : 0)) / 2;
  let [source, offset] = [(height - sources) / 2, top];
  const bands = streams.map((stream, i) => {
    const from = source + LABEL + widths[i] / 2;
    const to = offset + widths[i] / 2;
    source += LABEL + widths[i] + GAP;
    offset += widths[i];
    const bend = (join - lead) * 0.5;
    return {
      ...stream,
      idle: done(stream) === 0,
      unknown: stream.completed === null,
      width: widths[i],
      labelY: from - widths[i] / 2 - 8,
      path: `M0 ${from}H${lead}C${lead + bend} ${from} ${join - bend} ${to} ${join} ${to}H${width}`,
    };
  });
  const branchWidth = failed ? thickness(failed) : 0;
  const start = top + trunk - branchWidth / 2;
  const end = top + trunk + FAILED_GAP;
  const fork = join + (width - join) * 0.2;
  const bay = (width - fork) * 0.35;
  const branch = failed && {
    width: branchWidth,
    labelY: end + branchWidth / 2 + 18,
    path: `M${fork} ${start}C${fork + bay} ${start} ${fork + bay * 0.8} ${end} ${fork + bay * 1.8} ${end}H${width}`,
  };
  return { height: height + (failed ? 8 : 0), bands, branch, total, failed };
}

export function river(streams, minutes) {
  const chart = h("div", { class: "river" });
  let drawn = 0;
  new ResizeObserver(([entry]) => {
    const width = Math.floor(entry.contentRect.width);
    if (width === drawn || width === 0) return;
    drawn = width;
    chart.replaceChildren(draw(streams, width, minutes));
  }).observe(chart);
  return chart;
}

function draw(streams, width, minutes) {
  const { height, bands, branch, total, failed } = plan(streams, width);
  return svg(
    "svg",
    { viewBox: `0 0 ${width} ${height}`, height, role: "group", "aria-label": "Tasks by processor" },
    bands.map((band) => {
      const tasks = (band.completed ?? 0) + (band.failed ?? 0);
      const text = band.unknown ? UNKNOWN : band.idle ? "no tasks" : count(tasks);
      return svg(
        "a",
        { href: address("tasks", { processor: band.name }), class: `band ${streamOf(band.name)} ${band.idle ? "idle" : ""}`, "aria-label": `${band.name}: ${band.unknown ? "unknown" : text}` },
        svg("path", { class: "water", d: band.path, "stroke-width": band.width + (band.idle ? 0 : 0.5) }),
        !band.idle && svg("path", { class: `drift ${pace(tasks / minutes)}`, d: band.path, "stroke-width": Math.min(6, band.width * 0.4) }),
        svg("text", { x: 0, y: band.labelY }, svg("tspan", { class: "name" }, band.name), svg("tspan", { class: "tasks", dx: 8 }, text)),
      );
    }),
    branch && [
      svg("path", { class: "water lost", d: branch.path, "stroke-width": branch.width }),
      svg("text", { class: "lost", x: width, y: branch.labelY, "text-anchor": "end" }, `${count(failed)} failed`),
    ],
    total === 0 && !bands.some(({ unknown }) => unknown) && svg("text", { class: "tasks", x: width, y: height / 2 - 10, "text-anchor": "end" }, "Nothing flows in this period"),
  );
}

/** The particles are tasks on their way. They move faster where more tasks run per minute. */
const pace = (perMinute) => (perMinute > 20 ? "fast" : perMinute > 2 ? "steady" : "slow");
