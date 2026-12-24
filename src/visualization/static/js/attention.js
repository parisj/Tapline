/** What needs somebody, the most urgent first: where, what, since when and why. */

import { stationAddress } from "./board.js";
import { h } from "./dom.js";
import { preview } from "./file.js";
import { count, plural, since, words } from "./format.js";
import { address } from "./router.js";

const MOST = 3; // More are a click away. Whoever has more than that begins with these.

/** Everything that is wrong, with what the machine itself and its services report in front. */
export function problems({ attention = [], load = {} }, services = []) {
  const down = services.filter(({ state }) => state === "down").map(({ name }) => ({ kind: "service", name, stations: [] }));
  const behind = load.behind_minutes ? [{ kind: "behind", stations: [], waiting: load.waiting, minutes: load.behind_minutes }] : [];
  return [...down, ...behind, ...attention];
}

const place = (one) => (one.scope === "station" ? words(one.name) : one.scope === "all" ? "The facility" : words(one.name));

/** What is said about each kind: [where, what, more] */
const SAID = {
  service: (one) => [one.name, "Does not answer"],
  behind: (one) => ["All files", "Files come faster than they are finished", `${count(one.waiting)} are waiting, ${Math.round(one.minutes)} min of work`],
  unreachable: (one) => [one.name, "Cannot be reached"],
  silent: (one) => [place(one), "No files"],
  failing: (one) => [place(one), `${count(one.failed)} of ${plural(one.files, "file")} failed`, one.reason],
};

export const said = (one) => SAID[one.kind](one);

function whereTo(one, stations, params) {
  if (one.kind === "service") return address("system");
  if (one.stations.length === 1) return stationAddress(stations.find(({ key }) => key === one.stations[0]), { range: params.range });
  if (one.kind === "failing") return address("files", { state: "failed", processor: one.scope === "processor" ? one.name : null });
  return one.kind === "unreachable" ? address("pipeline") : null;
}

function entry(one, stations, params) {
  const [where, what, more] = said(one);
  const href = whereTo(one, stations, params);
  const around = one.stations.length > 1 ? plural(one.stations.length, "station") : one.group && words(one.group);
  return h(
    "li",
    null,
    h(
      href ? "a" : "div",
      { class: "problem", href },
      one.file ? preview(one.file, "thumb", "8rem") : h("span", { class: "thumb" }),
      h("span", { class: "where" }, h("strong", null, where), around && h("span", { class: "muted" }, around)),
      h("span", { class: "what-is-wrong" }, h("span", null, what), more && h("span", { class: "muted" }, more)),
      one.since && h("span", { class: "how-long muted" }, `for ${since(one.since)}`),
    ),
  );
}

export function attention(all, stations, params) {
  if (!all.length) return null;
  const list = (some) => h("ul", { class: "problems-now" }, some.map((one) => entry(one, stations, params)));
  return h(
    "section",
    { class: "attention", "aria-label": "Needs attention" },
    list(all.slice(0, MOST)),
    all.length > MOST && h("details", { id: "more-problems" }, h("summary", null, `${all.length - MOST} more`), list(all.slice(MOST))),
  );
}

/** The moments for the chart: when each problem began, by the name of the place. */
export const incidents = (all) => all.filter(({ since: from }) => from).map((one) => ({ since: one.since, text: said(one)[0] }));
