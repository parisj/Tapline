/** The lines of the facility in one table, and everything about the one that is chosen beside it. */

import { h } from "./dom.js";
import { fileLink, nameOf, preview } from "./file.js";
import { keepFitted } from "./fit.js";
import { clock, count, percent, since, words } from "./format.js";
import { when } from "./parts.js";
import { address } from "./router.js";

const TICKS = 4;
const MOST_FILES = 3;
const MOST_REASONS = 4;
const MOST_HAPPENED = 12;
const MOST_WRONG = 4;
const TOGETHER = 600; // seconds between the first and the last station of one cause, as on the server

export const stationAddress = ({ key, processor }, params = {}) => address("processors", { processor, station: key, ...params });

/** Always written the same way, so that the row is found again after the page was drawn anew. */
const lineAddress = (line, { range, file }) => address("overview", { range, line, file });

/** The lines in the order of the settings: [{ key, name, stations }]. Without lines every station stands for itself. */
export function linesOf(stations) {
  if (stations.every(({ group }) => !group)) return stations.map((station) => ({ key: station.key, name: station.name, stations: [station] }));
  const lines = new Map();
  for (const station of stations) {
    const key = station.group ?? station.key;
    if (!lines.has(key)) lines.set(key, { key, name: station.group ?? station.name, stations: [] });
    lines.get(key).stations.push(station);
  }
  return [...lines.values()];
}

const SAID = { failing: "Files fail", silent: "No files", unreachable: "Cannot be reached", idle: "Not in use", unknown: "Unknown", well: "Running" };
const TROUBLES = ["failing", "silent", "unreachable"];
const isTrouble = ({ state }) => TROUBLES.includes(state);

const total = (stations, what) => stations.reduce((sum, station) => sum + (station[what] ?? 0), 0);
const isKnown = (stations, what) => stations.some((station) => station[what] !== null && station[what] !== undefined);

/** The figures of some stations: files, the share that failed, and the share of the time in which they worked. */
export function figuresOf(stations, seconds) {
  const files = isKnown(stations, "files") ? total(stations, "files") : null;
  return {
    files,
    failed: files ? total(stations, "failures") / files : null,
    running: isKnown(stations, "still") ? Math.max(0, 1 - total(stations, "still") / (stations.length * seconds)) : null,
  };
}

/** How a line does, in a few words. */
export function condition(stations) {
  const wrong = stations.filter(isTrouble);
  if (wrong.length === 1) return stations.length === 1 ? SAID[wrong[0].state] : `${words(wrong[0].name)}: ${SAID[wrong[0].state].toLowerCase()}`;
  if (wrong.length) {
    const same = wrong.every(({ state }) => state === wrong[0].state);
    return `${wrong.length === stations.length ? "All" : count(wrong.length)} ${wrong.length === stations.length ? count(stations.length) : ""} stations: ${same ? SAID[wrong[0].state].toLowerCase() : "problems"}`.replace("  ", " ");
  }
  const running = stations.filter(({ state }) => state === "well").length;
  if (stations.some(({ state }) => state === "unknown")) return SAID.unknown;
  return running === stations.length ? SAID.well : running ? `${count(running)} of ${count(stations.length)} running` : SAID.idle;
}

const STEPS = [600, 900, 1800, 3600, 7200, 10_800, 14_400, 21_600]; // seconds between two times of the axis

/** Round times between two moments, at most `most` of them. */
export function clockTicks(from, to, most) {
  const step = STEPS.find((one) => (to - from) / one <= most) ?? STEPS.at(-1);
  const offset = new Date(from * 1000).getTimezoneOffset() * 60; // Round is what the clock on the wall shows.
  const first = Math.ceil((from - offset) / step) * step + offset;
  return Array.from({ length: Math.floor((to - first) / step) + 1 }, (_, i) => first + i * step);
}

/** Cuts a period where the number of stations with a problem changes: [{ from, to, stations, lasts }], without calm parts. */
export function troubled(episodes, from, to) {
  const own = episodes.map(({ station, since: begin, until }) => ({ station, begin: Math.max(from, begin), end: Math.min(to, until ?? to), lasts: until === null })).filter(({ begin, end }) => end > begin);
  const cuts = [...new Set(own.flatMap(({ begin, end }) => [begin, end]))].sort((a, b) => a - b);
  return cuts
    .slice(1)
    .map((end, i) => {
      const some = own.filter((one) => one.begin < end && one.end > cuts[i]);
      return { from: cuts[i], to: end, stations: new Set(some.map(({ station }) => station)).size, lasts: some.some(({ lasts }) => lasts) };
    })
    .filter(({ stations }) => stations > 0);
}

/** How much the whole facility does, next to what is usual. */
export function flow({ stations, load }, seconds) {
  const rounded = (n) => count(n === null ? null : Math.round(n));
  const all = figuresOf(stations, seconds);
  const well = stations.filter(({ state }) => state === "well").length;
  const fact = (name, value, more) => h("div", null, h("dt", null, name), h("dd", null, value, more && h("span", { class: "muted" }, more)));
  return h(
    "dl",
    { class: "figures" },
    fact("Stations running", count(well), `of ${count(stations.length)}`),
    fact("Files per minute", rounded(load.per_minute), load.usually !== null && `usually ${rounded(load.usually)}`),
    fact("Files failed", percent(all.failed), `of ${count(all.files)}`),
    fact("Running time", percent(all.running)),
  );
}

/** The line that needs somebody most: the one the first problem is about, otherwise the first. */
export const urgent = (lines, attention) => lines.find(({ stations }) => stations.some(({ key }) => attention[0]?.stations.includes(key))) ?? lines[0];

export function facility(data, params, seconds) {
  const { stations, times, step, episodes, attention } = data;
  const lines = linesOf(stations);
  const chosen = lines.find(({ key }) => key === params.line) ?? urgent(lines, attention);
  const [from, to] = [times[0] - step, times.at(-1)];
  const name = (text) => h("span", null, text);
  const table = h(
    "div",
    { class: "lines scroll", "data-content": "lines" },
    h("div", { class: "lines-row lines-names muted" }, name("Line"), axis(from, to), name("Files"), name("Failed"), name("Running")),
    lines.map((line) => lineRow(line, episodes.filter((one) => one.line === line.key), [from, to], line === chosen, params, seconds)),
  );
  return keepFitted(h("section", { class: `facility ${params.line ? "has-choice" : ""}`, "aria-label": "Lines" }, table, history(data, lines, params), detail(chosen, attention, params, seconds)));
}

/** Joins what began together on one line, the newest first: [{ line, kind, since, until, failed, files, stations }] */
export function happened(episodes) {
  const found = [];
  for (const { station, ...one } of episodes) {
    const same = found.find(({ line, kind, since: begin }) => line === one.line && kind === one.kind && Math.abs(begin - one.since) <= TOGETHER);
    if (!same) {
      found.push({ ...one, stations: [station] });
      continue;
    }
    same.stations.push(station);
    same.until = same.until === null || one.until === null ? null : Math.max(same.until, one.until);
    same.failed += one.failed;
    same.files += one.files;
  }
  return found.sort((a, b) => b.since - a.since);
}

/** What the bands show, in words. One station leads to its page, several to their line. */
function history({ stations, episodes, times, step }, lines, params) {
  const own = happened(episodes.filter(({ until }) => until === null || until > times[0] - step)).slice(0, MOST_HAPPENED);
  if (!own.length) return null;
  return h(
    "section",
    { class: "happened", "aria-label": "What happened" },
    h("h3", null, "What happened"),
    h(
      "ul",
      null,
      own.map((one) => {
        const station = one.stations.length === 1 && stations.find(({ key }) => key === one.stations[0]);
        const line = words(lines.find(({ key }) => key === one.line)?.name ?? one.line);
        const who = station ? (station.group ? `${words(station.name)}, ${line}` : line) : `${line}, ${count(one.stations.length)} stations`;
        const what = one.kind === "failing" ? `${count(one.failed)} of ${count(one.files)} files failed` : SAID[one.kind];
        const lasts = one.until === null;
        return h(
          "li",
          null,
          h(
            "a",
            { href: station ? stationAddress(station, { range: params.range }) : lineAddress(one.line, params) },
            h("span", { class: "muted" }, lasts ? `since ${clock(one.since)}` : `${clock(one.since)} to ${clock(one.until)}`),
            h("span", null, who),
            h("span", { class: lasts ? "needs" : "muted" }, what),
            h("span", { class: "muted" }, since(one.since, one.until ?? undefined)),
          ),
        );
      }),
    ),
  );
}

const place = (time, from, to) => (100 * (time - from)) / (to - from);

function axis(from, to) {
  const ticks = clockTicks(from, to, TICKS).filter((time) => place(time, from, to) < 80);
  return h(
    "span",
    { class: "axis-of-time" },
    ticks.map((time) => {
      const tick = h("span", { class: place(time, from, to) > 64 && "is-near-now" }, clock(time));
      tick.style.left = `${place(time, from, to)}%`;
      return tick;
    }),
    h("span", { class: "is-now" }, "now"),
  );
}

/** A line is one row of the same height, and all of it leads to what is known about the line. */
function lineRow({ key, name, stations }, episodes, [from, to], isChosen, params, seconds) {
  const own = figuresOf(stations, seconds);
  const band = h("span", { class: "band-of-time", "aria-hidden": "true" });
  for (const part of troubled(episodes, from, to)) {
    const mark = h("i", { class: part.lasts && "lasts", title: `${clock(part.from)} to ${clock(part.to)}: ${count(part.stations)} of ${count(stations.length)} with a problem` });
    Object.assign(mark.style, { left: `${place(part.from, from, to)}%`, width: `${place(part.to, from, to) - place(part.from, from, to)}%` });
    band.append(mark);
  }
  return h(
    "a",
    { class: "lines-row line-row", href: lineAddress(key, params), "aria-current": isChosen && "true", "aria-label": `${words(name)}: ${condition(stations)}` },
    h("span", { class: "line-name" }, h("strong", null, words(name)), h("span", { class: stations.some(isTrouble) ? "needs" : "muted" }, condition(stations))),
    band,
    h("span", { class: "num" }, count(own.files)),
    h("span", { class: "num" }, percent(own.failed)),
    h("span", { class: "num" }, percent(own.running)),
  );
}

/** Everything about one line: what is wrong now, how each station does, why files fail, and what the newest look like. */
function detail({ key, name, stations }, attention, params, seconds) {
  const keys = new Set(stations.map((station) => station.key));
  const wrong = attention.filter((one) => one.stations.some((key) => keys.has(key)));
  const reasons = new Map();
  for (const [text, n] of stations.flatMap((station) => station.reasons)) reasons.set(text, (reasons.get(text) ?? 0) + n);
  const newestFirst = (a, b) => b.at.localeCompare(a.at);
  const failed = stations.flatMap((station) => station.newest_failed).sort(newestFirst).slice(0, MOST_FILES);
  const files = failed.length ? failed : stations.map(({ newest }) => newest).filter(Boolean).sort(newestFirst).slice(0, MOST_FILES);
  return h(
    "section",
    { class: "detail", "aria-label": `Details of ${words(name)}` },
    h("h2", null, stations.length === 1 ? h("a", { href: stationAddress(stations[0], { range: params.range }) }, words(name)) : words(name)),
    wrong.length ? h("ul", { class: "wrong-now" }, wrong.slice(0, MOST_WRONG).map((one) => h("li", null, sentence(one, keys.size))), wrong.length > MOST_WRONG && h("li", { class: "muted" }, `${count(wrong.length - MOST_WRONG)} more`)) : h("p", { class: "muted" }, condition(stations)),
    stations.length > 1 && stationTable(stations, params, seconds),
    stations.length > 1 && h("p", { class: "more-stations", hidden: true }, h("a", { class: "link muted", href: address("connections", { by: "line", name: key }) }, `All ${count(stations.length)} stations`)),
    reasons.size > 0 && h("div", { "data-part": "why" }, h("h3", null, "Why files failed"), h("ul", { class: "reasons" }, [...reasons].sort((a, b) => b[1] - a[1]).slice(0, MOST_REASONS).map(([text, n]) => h("li", null, h("span", null, text), h("span", { class: "muted" }, count(n)))))),
    files.length > 0 && h("div", { "data-part": "pictures" }, h("h3", null, failed.length ? "Newest failures" : "Newest files"), h("ul", { class: "detail-files" }, files.map((file) => h("li", null, fileLink(file, address("overview", { ...params, file: file.task_id }), file.task_id === params.file, preview(file, "newest", "10rem"), h("span", { class: "key" }, nameOf(file)), h("span", { class: "muted" }, when(file.at))))))),
  );
}

function sentence(one, size) {
  const who = one.stations.length === 1 ? (size === 1 ? null : words(one.name ?? "")) : `${count(one.stations.length)} stations`;
  const what = one.kind === "failing" ? `${count(one.failed)} of ${count(one.files)} files failed` : SAID[one.kind].toLowerCase();
  const text = [who, what].filter(Boolean).join(": ");
  return [h("span", { class: "needs" }, text[0].toUpperCase() + text.slice(1)), one.since && h("span", { class: "muted" }, `for ${since(one.since)}`)];
}

/** One row per station, which leads to its page. */
export function stationTable(stations, params, seconds) {
  return h(
    "div",
    { class: "stations" },
    h("div", { class: "station muted" }, h("span", null, "Station"), h("span", null, "Files"), h("span", null, "Failed"), h("span", null, "Running")),
    stations.map((station) => {
      const own = figuresOf([station], seconds);
      return h(
        "a",
        { class: "station", "data-state": station.state, href: stationAddress(station, { range: params.range }), "aria-label": `${words(station.name)}: ${SAID[station.state]}` },
        h("span", { class: isTrouble(station) && "needs" }, words(station.name)),
        h("span", { class: "num" }, count(own.files)),
        h("span", { class: "num" }, percent(own.failed)),
        h("span", { class: "num" }, percent(own.running)),
      );
    }),
  );
}
