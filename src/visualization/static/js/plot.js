/** What all charts of signals share: round numbers for a scale, the axis of time, and drawing at the size there is. */

import { h, svg } from "./dom.js";
import { clock, since } from "./format.js";

const LETTER = 7; // px, about the width of one at 13 px
const APART = 10; // px between two labels

export const round = (value) => Math.round(value * 10) / 10;

/** points: [[x, y] or null, ...]. The line is open where a point is missing. */
export function path(points) {
  let isOpen = true;
  return points
    .map((point) => {
      const sign = isOpen ? "M" : "L";
      isOpen = !point;
      return point ? `${sign}${round(point[0])} ${round(point[1])}` : "";
    })
    .join("");
}

/**
 * The same points without the short gaps. A place that sends a file every second step has a line and not single dots; where
 * more is missing than usual the line stays open.
 */
export function joined(points) {
  const at = points.flatMap((point, i) => (point ? [i] : []));
  const apart = at.slice(1).map((step, i) => step - at[i]).sort((a, b) => a - b);
  const most = 2 * (apart[Math.floor(apart.length / 2)] ?? 1);
  return at.flatMap((step, i) => (i && step - at[i - 1] > most ? [null, points[step]] : [points[step]]));
}

/** Round values between two ends, about `wanted` of them, and how many digits they need. */
export function scaleOf(low, high, wanted) {
  const rough = (high - low) / wanted;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].find((one) => one * power >= rough * (1 - 1e-9)) * power;
  const first = Math.ceil(low / step - 1e-9);
  const values = Array.from({ length: Math.floor(high / step + 1e-9) - first + 1 }, (_, i) => Number(((first + i) * step).toPrecision(10)));
  const digits = Math.max(0, ...values.concat(step).map((value) => (String(Number(value.toPrecision(6))).split(".")[1] ?? "").length));
  return { values, digits };
}

/** Full hours between two moments, only those the number of hours can be divided by. */
export function hours(from, to, every) {
  const start = new Date(from * 1000);
  start.setMinutes(0, 0, 0);
  const found = [];
  for (let time = start / 1000; time <= to; time += 3600) if (time >= from && new Date(time * 1000).getHours() % every === 0) found.push(time);
  return found;
}

const every = (span, width) => [1, 2, 3, 6, 12].find((one) => (span / 3600 / one) * 58 <= width) ?? 24;

/** The times below a chart. From when something is wrong the axis has another colour, and says for how long. */
export function timeAxis({ x, left, right, y, times, begin }) {
  const [from, to] = [times[0], times.at(-1)];
  const taken = [];
  const nodes = [svg("line", { class: "rule", x1: left, x2: right, y1: y + 0.5, y2: y + 0.5 })];
  const put = (at, text, anchor, look) => {
    const width = text.length * LETTER;
    const start = anchor === "end" ? at - width : anchor === "start" ? at : at - width / 2;
    if (taken.some(([a, b]) => start < b + APART && start + width > a - APART)) return;
    taken.push([start, start + width]);
    nodes.push(svg("text", { x: round(at), y: y + 20, "text-anchor": anchor, class: look }, text));
  };
  put(right, "now", "end");
  if (begin) {
    const isBefore = begin < from;
    const at = isBefore ? left : x(begin);
    nodes.push(svg("path", { class: "odd-line", d: `M${round(at)} ${y + 0.5}H${right}`, "stroke-width": 2 }));
    nodes.push(svg("path", { class: "odd-line", d: `${isBefore ? "" : `M${round(at)} ${y - 4}v9`}M${right} ${y - 4}v9`, "stroke-width": 1.5 }));
    if (isBefore) put(left, `since ${clock(begin)}`, "start", "odd");
    else if (right - at < 78) put(Math.min(at + 4, right - 38), clock(begin), "end", "odd");
    else put(at, clock(begin), "middle", "odd");
    put((at + right) / 2, since(begin, to), "middle", "odd");
  }
  const step = every(to - from, right - left);
  for (const time of hours(from, to, step)) if (x(time) - left > 14) put(x(time), clock(time), "middle");
  return nodes;
}

/**
 * A place for a chart. draw(width, height) returns the drawing, and is called again when the size changes. A drawing can
 * have `reading`: (x) -> what is said about the moment there, or null.
 */
export function plot(draw, { look = "", onread } = {}) {
  const host = h("div", { class: `plot ${look}` });
  let size = "";
  const again = () => {
    const [width, height] = [host.clientWidth, host.clientHeight];
    if (!width || !height || size === `${width} ${height}`) return;
    size = `${width} ${height}`;
    const { nodes, reading } = draw(width, height);
    host.reading = reading;
    host.cursor = svg("g", { class: "cursor-of-plot" });
    host.replaceChildren(svg("svg", { width, height, "aria-hidden": "true" }, nodes, host.cursor));
    host.ondraw?.();
  };
  new ResizeObserver(again).observe(host);
  /** Draws something else at the same place. */
  host.redraw = (other) => {
    draw = other;
    size = "";
    again();
  };
  if (onread) readWithPointer(host, [host], [onread]);
  return host;
}

let pointer = null; // where it is, for a page that is drawn again below it
if (typeof addEventListener === "function") addEventListener("pointermove", ({ clientX, clientY, pointerType }) => (pointer = pointerType === "touch" ? null : { clientX, clientY }), { passive: true });
if (typeof document === "object") document.documentElement?.addEventListener("pointerleave", () => (pointer = null));

/** The pointer reads the plot it is over, wherever above the subject something else lies on it. */
export function readWithPointer(area, plots, onreads) {
  let last = null;
  const leave = () => {
    if (last !== null) readAt(plots[last], null, onreads[last]);
    last = null;
  };
  const move = ({ clientX, clientY }) => {
    const over = plots.findIndex((host) => {
      const { left, right, top, bottom } = host.getBoundingClientRect();
      return clientX >= left && clientX <= right && clientY >= top && clientY <= bottom;
    });
    if (over !== last) leave();
    if (over < 0 || !plots[over].reading) return;
    last = over;
    readAt(plots[over], plots[over].reading.nearest(clientX - plots[over].getBoundingClientRect().left), onreads[over]);
  };
  area.addEventListener("pointermove", move);
  for (const host of plots) {
    const former = host.ondraw;
    host.ondraw = () => (former?.(), pointer && move(pointer));
  }
  area.addEventListener("pointerleave", leave);
}

/** Marks a step in a plot and says what is known about it. Without a step the mark goes. */
export function readAt(host, step, onread) {
  host.step = step ?? null;
  const said = step === null || step === undefined ? null : host.reading.at(step);
  host.cursor?.replaceChildren(...(said ? [svg("line", { x1: round(said.x), x2: round(said.x), y1: said.top, y2: said.bottom }), said.y !== undefined && svg("circle", { cx: round(said.x), cy: round(said.y), r: said.radius ?? 5 })].filter(Boolean) : []));
  onread(said);
  return said;
}
