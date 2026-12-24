/** What went wrong in the facility and when, line by line, and how much the machine does. A line stays at its place. */

import { h } from "./dom.js";
import { preview } from "./file.js";
import { clock, count, percent, words } from "./format.js";
import { address } from "./router.js";

const MANY_LINES = 12; // more than these are shown without pictures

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

const total = (stations, what) => stations.reduce((sum, station) => sum + (station[what] ?? 0), 0);

/** How much the machine does, and whether that is as usual. */
export function flow({ stations, load }) {
  const rounded = (n) => count(n === null ? null : Math.round(n));
  const files = total(stations, "files");
  const fact = (name, value, more) => h("div", null, h("dt", null, name), h("dd", null, value, more && h("span", { class: "muted" }, more)));
  return h(
    "dl",
    { class: "figures" },
    fact("Files per minute", rounded(load.per_minute), load.usually !== null && `usually ${rounded(load.usually)}`),
    fact("Failed", percent(files ? total(stations, "failures") / files : null), `of ${count(files)} files`),
    fact("Waiting", count(load.waiting), load.waiting === 1 ? "file" : "files"),
    load.workers !== null && fact("Workers", count(load.busy), `of ${count(load.workers)} busy`),
  );
}

const STEPS = [600, 900, 1800, 3600, 7200, 10_800, 14_400]; // seconds between two times of the axis

/** Round times between two moments, at most `most` of them. */
export function clockTicks(from, to, most) {
  const step = STEPS.find((one) => (to - from) / one <= most) ?? STEPS.at(-1);
  const offset = new Date(from * 1000).getTimezoneOffset() * 60; // Round is what the clock on the wall shows.
  const first = Math.ceil((from - offset) / step) * step + offset;
  return Array.from({ length: Math.floor((to - first) / step) + 1 }, (_, i) => first + i * step);
}

/** How much of the width the words of an episode take. */
const room = () => (matchMedia("(max-width: 48rem)").matches ? 0.5 : 0.24);

/** Puts episodes that would cover each other into rows: [{ ...episode, begin, end, row }], begin and end from 0 to 1. */
export function inRows(episodes, from, to, wide) {
  const place = (time) => Math.min(1, Math.max(0, (time - from) / (to - from)));
  const rows = [];
  return episodes
    .filter(({ since, until }) => (until ?? to) > from && since < to)
    .map((episode) => {
      const [begin, end] = [place(episode.since), place(episode.until ?? to)];
      const isLate = begin > 1 - wide; // Then the words stand before its end.
      const [left, right] = isLate ? [Math.min(begin, end - wide), end] : [begin, Math.max(end, begin + wide)];
      let row = rows.findIndex((taken) => taken.every(([a, b]) => right <= a || left >= b));
      if (row === -1) row = rows.push([]) - 1;
      rows[row].push([left, right]);
      return { ...episode, begin, end, row, isLate };
    });
}

const WHAT = { silent: () => "no files", failing: ({ failed, files }) => `${count(failed)} of ${count(files)} failed` };

/** What went wrong on each line, and when: one row per line, and the time from left to right. */
export function timeline(data, params) {
  const { stations, times, step, episodes } = data;
  const lines = linesOf(stations);
  const [from, to] = [times[0] - step, times.at(-1)];
  const at = (time) => `${(100 * (time - from)) / (to - from)}%`;
  const ticks = clockTicks(from, to, 6);
  const placed = (element, styles) => (Object.assign(element.style, styles), element);
  const grid = () => ticks.map((time) => placed(h("i", { "aria-hidden": "true" }), { left: at(time) }));
  return h(
    "section",
    { class: `timeline ${lines.length > MANY_LINES ? "is-dense" : ""}`, "aria-label": "Lines" },
    h("div", { class: "axis-of-time muted", "aria-hidden": "true" }, h("div", null, ticks.map((time) => placed(h("span", null, clock(time)), { left: at(time) })), h("span", { class: "now-mark" }, "now"))),
    lines.map((line) => {
      const keys = new Set(line.stations.map(({ key }) => key));
      const own = inRows(episodes.filter(({ stations: some }) => some.some((key) => keys.has(key))), from, to, room());
      const track = h("div", { class: "track" }, grid(), own.map((one) => span(one, line, data, params, placed)));
      track.style.setProperty("--rows", Math.max(1, ...own.map(({ row }) => row + 1)));
      return h("section", { class: "plant", "aria-label": words(line.name) }, about(line, params), track);
    }),
  );
}

function about({ name, stations }, params) {
  const newest = stations.map((station) => station.newest).filter(Boolean).sort((a, b) => b.at.localeCompare(a.at))[0];
  const isOne = stations.length === 1;
  return [
    newest ? preview(newest, "line-picture", "8rem") : h("span", { class: "line-picture" }),
    h(
      "div",
      { class: "plant-name" },
      h("h2", null, isOne ? h("a", { href: stationAddress(stations[0], { range: params.range }) }, words(name)) : words(name)),
      h("p", { class: stations.some(isTrouble) ? "danger" : "muted" }, condition(stations)),
      !isOne && h("ul", { class: "segments" }, stations.map((station) => h("li", null, segment(station, params)))),
    ),
  ];
}

/** One episode: a bar for as long as it lasted, and in words who and what. */
function span(one, line, { stations }, { range }, placed) {
  const station = one.stations.length === 1 && stations.find(({ key }) => key === one.stations[0]);
  const who = station ? (line.stations.length === 1 ? null : words(station.name)) : `${count(one.stations.length)} stations`;
  const text = [who, WHAT[one.kind](one)].filter(Boolean).join(", ");
  const when = one.until === null ? `since ${clock(one.since)}` : `${clock(one.since)} to ${clock(one.until)}`;
  const element = h(station ? "a" : "span", { class: `episode ${one.isLate ? "is-late" : ""} ${one.until === null ? "lasts" : ""}`, href: station ? stationAddress(station, { range }) : null, title: `${text}, ${when}` }, h("span", null, text));
  placed(element, { left: `${100 * one.begin}%`, width: `${100 * (one.end - one.begin)}%` });
  element.style.setProperty("--row", one.row);
  return element;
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
