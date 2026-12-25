/** The course of a signal: the usual range as a band, the values as a line, and what is wrong in another colour from the moment it began. */

import { svg } from "./dom.js";
import { clock } from "./format.js";
import { linear } from "./scale.js";

const WIDTH = 1000; // The drawing is stretched to the width there is. Lines keep their thickness.
const HEIGHT = 100;
const AIR = 8;
const PAUSE = 2; // steps without a value that are bridged; a longer pause stays open

/** Lowest and highest value to be drawn, so that the usual range is always in sight. */
export function bounds(values, usual) {
  const all = [...values.filter((value) => value !== null), ...(usual ?? [])];
  if (!all.length) return [0, 1];
  const [low, high] = [Math.min(...all), Math.max(...all)];
  return low === high ? [low - 1, high + 1] : [low, high];
}

/** The line through the known values as pieces: [[[x, y], ...], ...]. A long pause begins a new one. */
export function pieces(values, x, y) {
  const found = [];
  let last = -Infinity;
  values.forEach((value, i) => {
    if (value === null) return;
    if (i - last > PAUSE + 1) found.push([]);
    found.at(-1).push([x(i), y(value)]);
    last = i;
  });
  return found;
}

const line = (points) => (points.length ? `M${points.map(([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`).join("L")}${points.length === 1 ? "h0" : ""}` : "");

/**
 * signal: { values, usual, since, isSilent }. times: the ends of the steps in seconds.
 * onread(i or null): the step below the pointer.
 */
export function curve({ values, usual, since, isSilent }, times, { label, onread } = {}) {
  const x = linear([0, Math.max(1, values.length - 1)], [0, WIDTH]);
  const y = linear(bounds(values, usual), [HEIGHT - AIR, AIR]);
  const step = times[1] - times[0];
  const begin = since ? Math.max(0, (since - times[0]) / step) : Infinity;
  const all = pieces(values, x, y);
  const from = x(begin);
  const calm = all.map((points) => points.filter(([at]) => at <= from)).filter((points) => points.length);
  // The highlighted part begins at the last calm point, so that the line has no gap.
  const wrong = isSilent || !since ? [] : all.map((points) => points.filter(([at], i) => at > from || points[i + 1]?.[0] > from)).filter((points) => points.length);
  const last = all.at(-1)?.at(-1);
  // From when it is wrong: since the last file, or since the value or the files changed.
  const marked = isSilent && last ? last[0] : since ? from : WIDTH;
  const cursor = svg("path", { class: "cursor", visibility: "hidden" });
  const drawing = svg(
    "svg",
    { class: "curve", viewBox: `0 0 ${WIDTH} ${HEIGHT}`, preserveAspectRatio: "none", ...(label ? { role: "img", "aria-label": `${label}, ${clock(times[0])} to ${clock(times.at(-1))}` } : { "aria-hidden": "true" }) },
    usual && svg("rect", { class: "usual", y: y(usual[1]), width: WIDTH, height: Math.max(1, y(usual[0]) - y(usual[1])) }),
    marked < WIDTH && svg("rect", { class: "since", x: marked.toFixed(1), width: (WIDTH - marked).toFixed(1), height: HEIGHT }),
    calm.length > 0 && svg("path", { class: "calm", d: calm.map(line).join("") }),
    wrong.length > 0 && svg("path", { class: "wrong", d: wrong.map(line).join("") }),
    isSilent && last && svg("path", { class: "nothing-came", d: `M${last[0].toFixed(1)} ${last[1].toFixed(1)}H${WIDTH}` }),
    onread && cursor,
  );
  if (onread) {
    drawing.addEventListener("pointermove", (event) => {
      const box = drawing.getBoundingClientRect();
      const at = ((event.clientX - box.left) / box.width) * (values.length - 1);
      const known = values.map((value, i) => [value, i]).filter(([value]) => value !== null);
      if (!known.length) return;
      const [, i] = known.reduce((best, one) => (Math.abs(one[1] - at) < Math.abs(best[1] - at) ? one : best));
      cursor.setAttribute("d", `M${x(i)} 0V${HEIGHT}`);
      cursor.setAttribute("visibility", "visible");
      onread(i);
    });
    drawing.addEventListener("pointerleave", () => {
      cursor.setAttribute("visibility", "hidden");
      onread(null);
    });
  }
  return drawing;
}
