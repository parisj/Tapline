/** The times below the curves: round ones, at the place where they are, and now at the end. */

import { h } from "./dom.js";
import { clock } from "./format.js";

const TICKS = 4;
const STEPS = [600, 900, 1800, 3600, 7200, 10_800, 14_400, 21_600]; // seconds between two times of the axis

/** Round times between two moments, at most `most` of them. */
export function clockTicks(from, to, most) {
  const step = STEPS.find((one) => (to - from) / one <= most) ?? STEPS.at(-1);
  const offset = new Date(from * 1000).getTimezoneOffset() * 60; // Round is what the clock on the wall shows.
  const first = Math.ceil((from - offset) / step) * step + offset;
  return Array.from({ length: Math.floor((to - first) / step) + 1 }, (_, i) => first + i * step);
}

export function timeline(times) {
  const [from, to] = [times[0], times.at(-1)];
  const place = (time) => (100 * (time - from)) / (to - from);
  return h(
    "span",
    { class: "axis-of-time" },
    clockTicks(from, to, TICKS)
      .filter((time) => place(time) < 80)
      .map((time) => {
        const tick = h("span", { class: `${place(time) > 64 ? "is-near-now" : ""} ${place(time) < 6 ? "is-first" : ""}` }, clock(time));
        tick.style.left = `${place(time)}%`;
        return tick;
      }),
    h("span", { class: "is-now" }, "now"),
  );
}
