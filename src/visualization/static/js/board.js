/** The facility over time, every line of stations, and how much the machine does. A line stays at its place. */

import { ends } from "./activity.js";
import { h, svg } from "./dom.js";
import { preview } from "./file.js";
import { clock, count, percent, words } from "./format.js";
import { address } from "./router.js";

const MANY_LINES = 12; // more than these are shown without pictures
const HIGH = 100;
const CLOSE = 45; // percent of the width that a name may take on a phone
const LEAST = 4; // a single file stays visible

export const stationAddress = ({ key, processor }, params = {}) => address("processors", { processor, station: key, ...params });

/** The lines in the order of the settings: [{ name, stations }]. Without lines every station stands for itself. */
export function linesOf(stations) {
  if (stations.every(({ group }) => !group)) return stations.map((station) => ({ name: station.name, stations: [station] }));
  const lines = new Map();
  for (const station of stations) lines.set(station.group, [...(lines.get(station.group) ?? []), station]);
  return [...lines].map(([group, own]) => ({ name: group ?? "others", stations: own }));
}

const SAID = { failing: "Files fail", silent: "No files", unreachable: "Cannot be reached", idle: "Not in use", unknown: "Unknown", well: "Running" };
const isTrouble = ({ state }) => ["failing", "silent", "unreachable"].includes(state);

/** What some stations finished together, step by step. A step nobody reported on is null. */
export function together(stations) {
  const sum = (side) =>
    (stations[0]?.[side] ?? []).map((_, i) => {
      const known = stations.map((station) => station[side][i]).filter((n) => n !== null);
      return known.length ? known.reduce((all, n) => all + n, 0) : null;
    });
  return { completed: sum("completed"), failed: sum("failed") };
}

/** Bars as two shapes: what was finished, and on top what failed. Each step is 1 wide, the highest is 100 high. */
export function shapes({ completed, failed }) {
  const top = Math.max(1, ...completed.map((done, i) => (done ?? 0) + (failed[i] ?? 0)));
  const tall = (n) => (n ? Math.max(LEAST, (n / top) * HIGH) : 0);
  const bar = (i, from, to) => (to > from ? `M${i} ${(HIGH - from).toFixed(1)}V${(HIGH - to).toFixed(1)}h.7V${(HIGH - from).toFixed(1)}Z` : "");
  return {
    top,
    done: completed.map((done, i) => bar(i, 0, tall(done))).join(""),
    failed: failed.map((lost, i) => bar(i, tall(completed[i]), tall(completed[i]) + tall(lost))).join(""),
  };
}

function bars(course, props) {
  const { done, failed } = shapes(course);
  return svg("svg", { class: "bars", viewBox: `0 -${LEAST} ${course.completed.length - 0.3} ${HIGH + LEAST}`, preserveAspectRatio: "none", "aria-hidden": "true", ...props }, svg("path", { class: "done", d: done }), svg("path", { class: "failed", d: failed }));
}

const share = (part, all) => percent(all ? part / all : null);
const total = (stations, what) => stations.reduce((sum, station) => sum + (station[what] ?? 0), 0);

/** All files of the facility over time, with the moments in which something began to go wrong. */
export function pulse({ stations, times, step, load }, incidents) {
  const course = together(stations);
  const [from, to] = [times[0] - step, times.at(-1)];
  const place = (time) => (100 * (time - from)) / (to - from);
  const files = total(stations, "files");
  const rate = h("dd", null);
  const name = h("dt", null);
  const read = (i) => {
    const n = i === null ? load.per_minute : (((course.completed[i] ?? 0) + (course.failed[i] ?? 0)) * 60) / step;
    rate.textContent = count(n === null ? null : Math.round(n));
    name.textContent = i === null ? "Files per minute" : `Files per minute, ${clock(times[i])}`;
  };
  read(null);
  const chart = h(
    "div",
    {
      class: "pulse-chart",
      onpointermove: (event) => {
        const box = chart.getBoundingClientRect();
        read(Math.min(times.length - 1, Math.max(0, Math.floor(((event.clientX - box.left) / box.width) * times.length))));
      },
      onpointerleave: () => read(null),
    },
    bars(course),
    marks(incidents.filter(({ since }) => since > from), place),
  );
  const fact = (label, value) => h("div", null, h("dt", null, label), h("dd", null, value));
  return h(
    "section",
    { class: "pulse", "aria-label": "All files" },
    h(
      "dl",
      { class: "figures" },
      h("div", null, name, rate),
      fact("Files", count(files)),
      fact("Failed", share(total(stations, "failures"), files)),
      fact("Waiting", count(load.waiting)),
      load.workers !== null && fact("Workers busy", `${count(load.busy)} of ${count(load.workers)}`),
    ),
    chart,
    h("p", { class: "ends muted" }, ends(times, step).map((text) => h("span", null, text))),
  );
}

/** Names of incidents above the moment they began. Two that are close stand below each other. */
function marks(incidents, place) {
  let before = -Infinity;
  let row = 0;
  return incidents
    .toSorted((a, b) => a.since - b.since)
    .map(({ since, text }) => {
      const at = place(since);
      row = at - before < CLOSE ? row + 1 : 0;
      before = at;
      const mark = h("span", { class: `mark ${at > 70 ? "is-late" : ""}` }, h("span", null, text));
      mark.style.left = `${at}%`;
      mark.style.setProperty("--row", row);
      return mark;
    });
}

/** Every line: what it saw last, how much came, and its stations. */
export function board(stations, params) {
  const lines = linesOf(stations);
  return h("section", { class: `board ${lines.length > MANY_LINES ? "is-dense" : ""}`, "aria-label": "Lines" }, lines.map((line) => card(line, params)));
}

function card({ name, stations }, params) {
  const isOne = stations.length === 1;
  const newest = stations.map((station) => station.newest).filter(Boolean).sort((a, b) => b.at.localeCompare(a.at))[0];
  const course = together(stations);
  const title = isOne ? h("a", { href: stationAddress(stations[0], { range: params.range }) }, words(name)) : words(name);
  return h(
    "section",
    { class: "plant", "aria-label": words(name) },
    newest ? preview(newest, "line-picture", "(max-width: 48rem) 40vw, 14rem") : h("span", { class: "line-picture" }),
    h("header", null, h("h2", null, title), h("p", { class: stations.some(isTrouble) ? "danger" : "muted" }, condition(stations))),
    course.completed.length > 0 && bars(course),
    !isOne && h("ul", { class: "segments" }, stations.map((station) => h("li", null, segment(station, params)))),
    h("p", { class: "line-files muted" }, h("span", null, `${count(stations.every(({ files }) => files === null) ? null : total(stations, "files"))} files`), h("span", null, `${share(total(stations, "failures"), total(stations, "files"))} failed`)),
  );
}

/** How a line does, in a few words. */
export function condition(stations) {
  const wrong = stations.filter(isTrouble).length;
  if (wrong && stations.length === 1) return SAID[stations[0].state];
  if (wrong) return `${wrong === stations.length ? "All" : `${count(wrong)} of`} ${count(stations.length)} with a problem`;
  const running = stations.filter(({ state }) => state === "well").length;
  if (stations.some(({ state }) => state === "unknown")) return SAID.unknown;
  return running === stations.length ? SAID.well : running ? `${count(running)} of ${count(stations.length)} running` : SAID.idle;
}

const segment = (station, { range }) => {
  const said = `${words(station.name)}: ${SAID[station.state]}`;
  return h("a", { class: "station", "data-state": station.state, href: stationAddress(station, { range }), "aria-label": said, title: said });
};
