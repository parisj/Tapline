/** Every station of the facility, by line. A station stays at its place, so that somebody learns where to look. */

import { h } from "./dom.js";
import { count, percent, words } from "./format.js";
import { figures } from "./parts.js";
import { address } from "./router.js";

const MANY = 12; // more than these are segments without names

export const stationAddress = ({ key, processor }, params = {}) => address("processors", { processor, station: key, ...params });

/** [[group, stations], ...] in the order of the settings. */
export function byGroup(stations) {
  const groups = new Map();
  for (const station of stations) groups.set(station.group, [...(groups.get(station.group) ?? []), station]);
  return [...groups];
}

const SAID = { failing: "Files fail", silent: "No files", unreachable: "Cannot be reached", idle: "Not in use", unknown: "Unknown", well: "Running" };
const isTrouble = ({ state }) => ["failing", "silent", "unreachable"].includes(state);

/** Every line with one segment per station. Few stations have their names, many have them where the pointer is and on their page. */
export function board(stations, params) {
  const hasNames = stations.length <= MANY;
  return h(
    "section",
    { class: `board ${hasNames ? "has-names" : ""}`, "aria-label": "Stations" },
    byGroup(stations).map(([group, own]) =>
      h(
        "div",
        { class: "line-of-stations" },
        !hasNames && h("h2", null, group ? words(group) : "Stations"),
        !hasNames && h("p", { class: own.some(isTrouble) ? "danger" : "muted" }, condition(own)),
        h("ul", null, own.map((station) => h("li", null, segment(station, params, hasNames)))),
      ),
    ),
  );
}

/** How a line does, in a few words. */
export function condition(stations) {
  const wrong = stations.filter(isTrouble).length;
  if (wrong) return `${wrong === stations.length ? "All" : `${count(wrong)} of`} ${count(stations.length)} with a problem`;
  const running = stations.filter(({ state }) => state === "well").length;
  if (stations.some(({ state }) => state === "unknown")) return SAID.unknown;
  return running === stations.length ? SAID.well : running ? `${count(running)} of ${count(stations.length)} running` : SAID.idle;
}

const segment = (station, { range }, hasName) =>
  h(
    "a",
    { class: "station", "data-state": station.state, href: stationAddress(station, { range }), "aria-label": `${words(station.name)}: ${SAID[station.state]}`, title: `${words(station.name)}: ${SAID[station.state]}` },
    hasName && [h("span", null, words(station.name)), h("span", { class: isTrouble(station) ? "danger" : "muted" }, SAID[station.state])],
  );

/** The machine that does the work for all of them, in one line: how much it does, what it loses, and whether it keeps up. */
export function flow({ stations, load }) {
  const total = (what) => stations.reduce((sum, station) => sum + (station[what] ?? 0), 0);
  const files = total("files");
  return figures([
    ["Files per minute", count(load.per_minute === null ? null : Math.round(load.per_minute))],
    ["Failed in the last hour", percent(files ? total("failures") / files : null)],
    ["Waiting", count(load.waiting)],
  ]);
}
