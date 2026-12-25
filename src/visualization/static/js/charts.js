/** Draws charts as SVG, in one colour, with another for failures only. Each chart has a tooltip for pointer and keyboard, and the same data as a table. */

import { h, svg } from "./dom.js";
import { axis, count, number } from "./format.js";
import { table } from "./parts.js";
import { density, extent, linear, ticks } from "./scale.js";

const HEIGHT = 200;
const MARGIN = { top: 8, right: 16, bottom: 24, left: 36 };
const SLOT_PER_LABEL = 72;

const isKnown = (step) => step !== undefined && step.avg !== null;

/** steps: [{ time, avg, min, max }]. Returns the drawing of the line, of its pauses, and of the range. */
export function paths(steps, x, y) {
  const at = (step) => `${x(step.time).toFixed(1)} ${y(step.avg).toFixed(1)}`;
  const line = steps.map((step, i) => (isKnown(step) ? `${isKnown(steps[i - 1]) ? "L" : "M"}${at(step)}h0` : "")).join("");
  const pauses = steps
    .map((step, i) => {
      if (!isKnown(step) || isKnown(steps[i + 1])) return "";
      const next = steps.slice(i + 1).find(isKnown);
      return next ? `M${at(step)}L${at(next)}` : "";
    })
    .join("");
  // The range ends where nothing was recorded. A step on its own is an upright stroke.
  const band = steps
    .map((step, i) => {
      if (!isKnown(step) || step.min === null) return "";
      const [here, next] = [x(step.time).toFixed(1), steps[i + 1]];
      if (step.min === step.max && (!isKnown(next) || next.min === next.max)) return "";
      if (isKnown(next)) return `M${here} ${y(step.max).toFixed(1)}L${x(next.time).toFixed(1)} ${y(next.max).toFixed(1)}V${y(next.min).toFixed(1)}L${here} ${y(step.min).toFixed(1)}Z`;
      return isKnown(steps[i - 1]) ? "" : `M${here} ${y(step.max).toFixed(1)}V${y(step.min).toFixed(1)}`;
    })
    .join("");
  return { line, pauses, band };
}

/** Redraws when the width changes, so that text keeps its size. */
function responsive(label, draw) {
  const tip = h("div", { class: "tip", hidden: true });
  const canvas = h("div");
  const chart = h("div", { class: "chart", role: "group", "aria-label": label }, canvas, tip);
  let width = 0;
  new ResizeObserver(([entry]) => {
    const next = Math.floor(entry.contentRect.width);
    if (next === width || next === 0) return;
    width = next;
    canvas.replaceChildren(draw(width, pointer(chart, tip, () => width)));
  }).observe(chart);
  return chart;
}

function pointer(chart, tip, widthOf) {
  return {
    show(x, ...content) {
      tip.replaceChildren(...content.map((part) => (part instanceof Node ? part : document.createTextNode(part))));
      tip.hidden = false;
      tip.style.maxWidth = `${widthOf()}px`;
      const right = x + 6 + tip.offsetWidth <= widthOf() ? x + 6 : x - 6 - tip.offsetWidth;
      tip.style.left = `${Math.max(0, right)}px`;
    },
    hide() {
      tip.hidden = true;
    },
  };
}

function frame(width, xTicks, yTicks, x, y, formatX = axis(xTicks), formatY = axis(yTicks)) {
  const bottom = HEIGHT - MARGIN.bottom;
  return [
    yTicks.map((value) => [
      svg("line", { class: "grid", x1: MARGIN.left, x2: width - MARGIN.right, y1: y(value), y2: y(value) }),
      svg("text", { x: MARGIN.left - 8, y: y(value) + 4, "text-anchor": "end" }, formatY(value)),
    ]),
    xTicks.map((value) => svg("text", { x: x(value), y: bottom + 20, "text-anchor": "middle" }, formatX(value))),
  ];
}

const plot = (width, ...content) =>
  svg("svg", { viewBox: `0 0 ${width} ${HEIGHT}`, height: HEIGHT, "aria-hidden": "true" }, content);

const span = (width) => [MARGIN.left, width - MARGIN.right];
const rise = [HEIGHT - MARGIN.bottom, MARGIN.top];

const every = (items, width) => {
  const step = Math.max(1, Math.ceil(items.length / (width / SLOT_PER_LABEL)));
  return items.filter((_, i) => i % step === 0);
};

const asTable = (label, columns, rows) => h("details", { id: `table-${label}` }, h("summary", null, "Show as table"), table(label, columns, rows));

/** The moment the reader chose in each chart. A refresh returns to it, even when the time axis has moved on. */
const chosen = new Map();

/**
 * A chart over one shared x axis that can be read with the pointer and the arrow keys.
 * highest: the largest value (or lowest, if negative), marks: (x, y) -> shapes, readings: index -> [[value, name?, look?]],
 * dot: index -> value to mark on a line
 */
function timeline({ label, x: positions, bounds, least, marks, readings, dot, formatX, formatY }) {
  return responsive(label, (width, tip) => {
    const yTicks = ticks(...bounds, 4, least);
    const x = linear([positions[0], positions.at(-1)], span(width));
    const y = linear([yTicks[0], yTicks.at(-1)], rise);
    const cursor = svg("line", { class: "cursor", y1: MARGIN.top, y2: rise[0], visibility: "hidden" });
    const at = svg("circle", { class: "at", r: 3.5, visibility: "hidden" });
    const nearest = (moment) =>
      positions.reduce((best, position, i) => (Math.abs(position - moment) < Math.abs(positions[best] - moment) ? i : best), 0);

    let index = chosen.has(label) ? nearest(chosen.get(label)) : positions.length - 1;
    const show = () => {
      const place = x(positions[index]);
      cursor.setAttribute("x1", place);
      cursor.setAttribute("x2", place);
      const value = dot?.(index) ?? null;
      at.setAttribute("visibility", value === null ? "hidden" : "visible");
      at.setAttribute("cx", place);
      at.setAttribute("cy", value === null ? 0 : y(value));
      cursor.setAttribute("visibility", "visible");
      const rows = readings(index).map(([value, name, look]) =>
        h("span", { class: look }, h("strong", null, (formatY ?? number)(value)), name && ` ${name}`),
      );
      tip.show(place, h("span", { class: "moment" }, formatX(positions[index])), ...rows);
    };
    const choose = (next) => {
      index = Math.min(positions.length - 1, Math.max(0, next));
      chosen.set(label, positions[index]);
      show();
    };
    const leave = () => {
      cursor.setAttribute("visibility", "hidden");
      at.setAttribute("visibility", "hidden");
      tip.hide();
    };
    const step = (positions.length - 1) / (width - MARGIN.left - MARGIN.right);
    return h(
      "div",
      {
        role: "img",
        tabindex: "0",
        "aria-label": `${label}. Use the arrow keys to read values.`,
        onpointermove: (event) => choose(Math.round((event.offsetX - MARGIN.left) * step)),
        onpointerleave: leave,
        onfocus: show,
        onblur: leave,
        onkeydown: (event) => {
          const move = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
          if (!move) return;
          event.preventDefault();
          choose(index + move);
        },
      },
      plot(width, frame(width, every(positions, width), yTicks, x, y, formatX, formatY), marks(x, y), cursor, at),
    );
  });
}

const timeTable = (label, positions, xName, formatX, series) =>
  asTable(
    label,
    [
      { name: xName, cell: (i) => formatX(positions[i]) },
      ...series.map(({ name, values }) => ({ name, num: true, cell: (i) => number(values[i]) })),
    ],
    [...positions.keys()],
  );

/** One line. A value nobody recorded breaks it, and a single value between two breaks becomes a dot. */
export function line({ label, x: positions, xName, values, formatX }) {
  const path = (x, y) =>
    values.map((value, i) => (value === null ? "" : `${(values[i - 1] ?? null) === null ? "M" : "L"}${x(positions[i])} ${y(value)}h0`)).join("");
  const chart = timeline({
    label,
    x: positions,
    bounds: extent([0, ...values]),
    marks: (x, y) => svg("path", { class: "line", d: path(x, y) }),
    readings: (i) => [[values[i]]],
    dot: (i) => values[i],
    formatX,
  });
  return h("figure", null, chart, timeTable(label, positions, xName, formatX, [{ name: "value", values }]));
}

/**
 * One column per step, divided by series: [{ name, look?, values }], from bottom to top.
 * A step is empty when any of its values is unknown.
 */
export function columns({ label, x: positions, xName, series, formatX }) {
  const steps = positions.map((_, i) => {
    const values = series.map((one) => one.values[i]);
    if (values.includes(null)) return null;
    let from = 0;
    return values.map((value) => [from, (from += value)]);
  });
  const chart = timeline({
    label,
    x: positions,
    bounds: extent([0, ...steps.map((step) => step?.at(-1)[1] ?? 0)]),
    least: 1, // Columns count things.
    marks: (x, y) => {
      const wide = Math.max(1, (x(positions[1] ?? positions[0] + 1) - x(positions[0])) * 0.56);
      return steps.map((step, i) =>
        step?.map(([from, to], layer) =>
          to > from && svg("rect", { class: `bar ${series[layer].look ?? ""}`, x: x(positions[i]) - wide / 2, width: wide, y: y(to), height: y(from) - y(to) }),
        ),
      );
    },
    readings: (i) => series.map(({ name, look, values }) => [values[i], name, look]).filter(([value], n) => n === 0 || value !== 0),
    formatX,
  });
  return h("figure", null, chart, timeTable(label, positions, xName, formatX, series));
}

/** The mean of a metric over time, and the range its values were in: [{ time, avg, min, max }]. A pause is a thinner line. */
export function course({ label, steps, formatX, formatY }) {
  const known = steps.filter((step) => step.avg !== null);
  return timeline({
    label,
    x: steps.map(({ time }) => time),
    bounds: extent(known.flatMap(({ min, max }) => [min, max])),
    marks: (x, y) => Object.entries(paths(steps, x, y)).map(([name, d]) => d && svg("path", { class: name, d })).reverse(),
    readings: (i) => [[steps[i].avg]],
    dot: (i) => steps[i].avg,
    formatX,
    formatY,
  });
}

/** Columns for a histogram or for categories. */
export function bars({ label, labels, values, xName, formatX = String }) {
  const chart = responsive(label, (width, tip) => {
    const yTicks = ticks(0, extent(values)[1], 4);
    const y = linear([0, yTicks.at(-1)], rise);
    const slot = (width - MARGIN.left - MARGIN.right) / values.length;
    const thick = Math.min(slot - 2, 48);
    const center = (i) => MARGIN.left + slot * (i + 0.5);
    const show = (i) => tip.show(center(i), h("strong", null, count(values[i])), ` at ${formatX(labels[i])}`);
    return plot(
      width,
      frame(width, every([...labels.keys()], width), yTicks, center, y, (i) => formatX(labels[i]), count),
      values.map((value, i) => [
        svg("rect", { class: "hit", x: center(i) - slot / 2, y: MARGIN.top, width: slot, height: rise[0] - MARGIN.top, onpointerenter: () => show(i), onpointerleave: tip.hide }),
        svg("rect", { class: "bar", x: center(i) - thick / 2, width: thick, y: y(value), height: rise[0] - y(value), onpointerenter: () => show(i), onpointerleave: tip.hide }),
      ]),
      svg("line", { class: "axis", x1: MARGIN.left, x2: width - MARGIN.right, y1: rise[0], y2: rise[0] }),
    );
  });
  const columns = [
    { name: xName, cell: (i) => formatX(labels[i]) },
    { name: "Count", num: true, cell: (i) => count(values[i]) },
  ];
  return h("figure", null, chart, asTable(label, columns, [...labels.keys()]));
}

/** Points, and optionally the outline of their spread. */
export function scatter({ label, points, outline, note, hasTable = true }) {
  const chart = responsive(label, (width, tip) => {
    const all = outline ? [...points, ...outline] : points;
    const bounds = (side) => extent(all.map((point) => point[side]));
    const xTicks = ticks(...bounds(0), Math.floor(width / 120));
    const yTicks = ticks(...bounds(1), 4);
    const x = linear([xTicks[0], xTicks.at(-1)], span(width));
    const y = linear([yTicks[0], yTicks.at(-1)], rise);
    const show = ([px, py]) => () => tip.show(x(px), h("strong", null, `${number(px)}, ${number(py)}`));
    return plot(
      width,
      frame(width, xTicks, yTicks, x, y),
      points.map((point) => svg("circle", { class: "dot", cx: x(point[0]), cy: y(point[1]), r: 4, onpointerenter: show(point), onpointerleave: tip.hide })),
      outline && svg("path", { class: "outline", d: `M${outline.map(([px, py]) => `${x(px)} ${y(py)}`).join("L")}` }),
    );
  });
  const columns = ["x", "y"].map((name, side) => ({ name, num: true, cell: (point) => number(point[side]) }));
  return h("figure", null, chart, outline && h("p", { class: "small muted" }, note), hasTable && asTable(label, columns, points));
}

/** Counts on a grid: the darker, the more. */
export function heatmap({ label, rows, x: xEdges, y: yEdges }) {
  const [, max] = extent(rows.flat());
  const chart = responsive(label, (width, tip) => {
    const xTicks = ticks(xEdges[0], xEdges.at(-1), Math.floor(width / 120)).filter((t) => t >= xEdges[0] && t <= xEdges.at(-1));
    const yTicks = ticks(yEdges[0], yEdges.at(-1), 4).filter((t) => t >= yEdges[0] && t <= yEdges.at(-1));
    const x = linear([xEdges[0], xEdges.at(-1)], span(width));
    const y = linear([yEdges[0], yEdges.at(-1)], rise);
    const cellWidth = (width - MARGIN.left - MARGIN.right) / rows[0].length;
    const cellHeight = (rise[0] - rise[1]) / rows.length;
    const cells = rows.flatMap((row, r) =>
      row.map((value, c) => {
        if (value <= 0) return null;
        const left = MARGIN.left + c * cellWidth;
        return svg("rect", {
          class: "cell",
          x: left,
          y: rise[0] - (r + 1) * cellHeight,
          width: cellWidth,
          height: cellHeight,
          "fill-opacity": density(value, max),
          onpointerenter: () => tip.show(left, h("strong", null, number(value))),
          onpointerleave: tip.hide,
        });
      }),
    );
    return plot(width, frame(width, xTicks, yTicks, x, y), cells);
  });
  const filled = rows.flatMap((row, r) => row.map((value, c) => ({ value, r, c }))).filter(({ value }) => value > 0);
  const columns = [
    { name: "x from", num: true, cell: ({ c }) => number(xEdges[c]) },
    { name: "y from", num: true, cell: ({ r }) => number(yEdges[r]) },
    { name: "Count", num: true, cell: ({ value }) => number(value) },
  ];
  return h("figure", null, chart, h("p", { class: "small muted" }, `Darker means more. Highest: ${number(max)}`), asTable(label, columns, filled));
}
