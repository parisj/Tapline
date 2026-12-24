/** What a processor did over time: one bar per step, as high as the number of files, failures in red on top. */

import { h, svg } from "./dom.js";
import { clock, count, plural } from "./format.js";

const HEIGHT = 40;
const DAY = 86_400;
const LOWEST = 3; // a single file stays visible next to a hundred

/** Files per step from rates per minute. A rate is null where nothing was recorded, and stays null in the result. */
export function filesPerStep(completed, failed, seconds) {
  const files = (rate) => (rate === null ? null : Math.round((rate * seconds) / 60));
  return completed.map((rate, i) => (rate === null ? null : { completed: files(rate), failed: files(failed ? failed[i] : 0) }));
}

const failures = (failed) => {
  if (failed === null) return ", failures unknown";
  return failed ? `, ${count(failed)} failed` : "";
};

/** The highest bar of all processors. They share it, so that heights can be compared between rows. */
export const highest = (rows) => Math.max(1, ...rows.flat().map((step) => (step ? step.completed + step.failed : 0)));

/** onpick(since, until): called with the time of the bar that was clicked */
export function activity(steps, { times, seconds, top, label, onpick }) {
  const width = steps.length * 4;
  const tall = (files) => (!files ? 0 : Math.max(LOWEST, (files / top) * (HEIGHT - 1)));
  const total = steps.reduce((sum, step) => sum + (step ? step.completed + step.failed : 0), 0);
  return svg(
    "svg",
    { class: "activity", viewBox: `0 0 ${width} ${HEIGHT}`, preserveAspectRatio: "none", role: "img", "aria-label": `${label}: ${plural(total, "file")}` },
    steps.map((step, i) => {
      if (!step) return null;
      const x = i * 4;
      const failed = tall(step.failed);
      const completed = tall(step.completed);
      const until = clock(times[i]);
      const from = clock(times[i] - seconds);
      return svg(
        "g",
        onpick && step.completed + step.failed > 0 && { class: "can", onclick: () => onpick(times[i] - seconds, times[i]) },
        svg("title", null, `${from} to ${until}: ${plural(step.completed, "file")}${failures(step.failed)}`),
        svg("rect", { class: "touch", x, y: 0, width: 4, height: HEIGHT }),
        svg("rect", { class: "base", x, y: HEIGHT - 1, width: 4, height: 1 }),
        completed > 0 && svg("rect", { class: "done", x: x + 0.5, y: HEIGHT - completed, width: 3, height: completed }),
        failed > 0 && svg("rect", { class: "failed", x: x + 0.5, y: HEIGHT - completed - failed, width: 3, height: failed }),
      );
    }),
  );
}

/** Where the bars begin and end. A day later the clock shows the same time again. */
export const ends = (times, seconds) => {
  const start = clock(times[0] - seconds);
  return [times.at(-1) - times[0] + seconds >= DAY ? `yesterday ${start}` : start, clock(times.at(-1))];
};

/** Says what a column of bars shows: the time it covers, and what the highest bar stands for. */
export const activityHeading = (times, seconds, top) =>
  h(
    "span",
    { class: "scale" },
    h("span", null, seconds === 60 ? "Files per minute" : `Files per ${seconds / 60} minutes`, `, highest bar ${count(top)}`),
    ends(times, seconds).map((text) => h("span", null, text)),
  );
