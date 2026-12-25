/** What a processor measured over time, small enough for a row: the mean as a line, and the range of the values around it. */

import { svg } from "./dom.js";
import { clock } from "./format.js";
import { extent, linear } from "./scale.js";

const WIDTH = 1000; // The drawing is stretched to the width there is. Lines keep their thickness.
const HEIGHT = 100;
const AIR = 6; // so that a thick line is not cut off at its highest point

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

/**
 * period: [from, to] in seconds. onread(step or null): the step below the pointer. onpick(since, until): a click on it.
 * Without a pointer the same values are on the page of the metric.
 */
export function trend(steps, { period, label, bounds, onread, onpick }) {
  const x = linear(period, [0, WIDTH]);
  const y = linear(bounds ?? extent(steps.filter(isKnown).flatMap(({ min, max }) => [min, max])), [HEIGHT - AIR, AIR]);
  const { line, pauses, band } = paths(steps, x, y);
  const known = steps.filter(isKnown);
  const cursor = svg("path", { class: "cursor", visibility: "hidden" });
  const length = steps.length > 1 ? steps[1].time - steps[0].time : 60;
  const below = (event) => {
    const box = drawing.getBoundingClientRect();
    const moment = period[0] + ((event.clientX - box.left) / box.width) * (period[1] - period[0]);
    return known.reduce((best, step) => (Math.abs(step.time - moment) < Math.abs(best.time - moment) ? step : best));
  };
  const drawing = svg(
    "svg",
    {
      class: "trend",
      viewBox: `0 0 ${WIDTH} ${HEIGHT}`,
      preserveAspectRatio: "none",
      role: "img",
      "aria-label": `${label}, ${clock(period[0])} to ${clock(period[1])}`,
      onpointermove: (event) => {
        const step = below(event);
        cursor.setAttribute("d", `M${x(step.time)} 0V${HEIGHT}`);
        cursor.setAttribute("visibility", "visible");
        onread?.(step);
      },
      onpointerleave: () => {
        cursor.setAttribute("visibility", "hidden");
        onread?.(null);
      },
      onclick: (event) => {
        const { time } = below(event);
        onpick?.(time - length, time);
      },
    },
    svg("rect", { class: "touch", width: WIDTH, height: HEIGHT }),
    band && svg("path", { class: "band", d: band }),
    svg("path", { class: "pauses", d: pauses }),
    svg("path", { class: "line", d: line }),
    cursor,
  );
  return drawing;
}
