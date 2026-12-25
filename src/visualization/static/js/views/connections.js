/** What is connected to what: a list of lines, devices, processors or metrics, and beside it all that belongs to the chosen one. */

import { failure, get } from "../api.js";
import { stationAddress } from "../board.js";
import { h } from "../dom.js";
import { count, plural, words } from "../format.js";
import { empty, heading, loading, notice, tabs } from "../parts.js";
import { address } from "../router.js";

const DAY = 1440;
const MOST_ROWS = 100;
const MOST_NAMES = 6;
const HERE = "This machine";

/** What is chosen is in the answers already, so nothing is asked for again. */
export const local = ["by", "name", "text", "all"];

/** Whoever goes on to another name begins at its top. */
export const isOther = (before, after) => before.by !== after.by || before.name !== after.name;

export const title = () => "Connections";

export const load = () => ({ setup: get("setup"), facility: get("stations", { range: "1h" }), metrics: get("metrics", { time_range: DAY }) });

/** By what the folders can be looked at. The names of one kind lead to those of the others. */
const KINDS = [
  { key: "line", one: "Line", many: "Lines", of: ({ line }) => (line ? [line] : []), say: words },
  { key: "device", one: "Device", many: "Devices", of: ({ device }) => [device], say: (name) => name },
  { key: "processor", one: "Processor", many: "Processors", of: ({ processor }) => [processor], say: words },
  { key: "metric", one: "Metric", many: "Metrics", of: ({ metrics }) => metrics, say: words },
];

const to = (by, name, text) => address("connections", { by, name, text });

export function render({ setup, facility, metrics }, params) {
  const { text } = params;
  const wait = [heading("Connections")];
  if (!setup || !facility) return [wait, loading()];
  if (!setup.ok) return [wait, notice(failure(setup, "The settings are"))];
  if (!facility.ok) return [wait, notice(failure(facility, "The stations are"))];
  const routes = routesOf(facility.data.stations, setup.data, metrics?.data?.metrics ?? []);
  if (!routes.length) return [wait, empty("No folder is watched yet.")];
  const kinds = KINDS.filter(({ of }) => routes.some((route) => of(route).length));
  const kind = kinds.find(({ key }) => key === params.by) ?? kinds[0];
  const head = heading("Connections", finder(params), null, tabs("Look at", kinds.map(({ key, many }) => [key, many]), kind.key, (by) => to(by, null, text)));
  const found = fitting(routes, text);
  const names = entriesOf(found, kind.of);
  if (kind.key !== "line") names.sort((a, b) => a.name.localeCompare(b.name, "en", { numeric: true })); // Lines have an order of their own.
  const chosen = names.find(({ name }) => name === params.name) ?? names[0];
  if (!chosen) return [head, empty("Nothing has this name.")];
  return [
    head,
    h(
      "div",
      { class: `browse ${params.name ? "has-choice" : ""}` },
      list(kind, names, chosen, text),
      detail(kind, chosen.name, found.filter((route) => kind.of(route).includes(chosen.name)), kinds, params),
    ),
  ];
}

/** One route per folder: where it is, which processor it goes to, and what is measured there. */
export function routesOf(stations, { folders, clients }, metrics) {
  const known = new Map(folders.map((folder) => [folder.key, folder]));
  const addresses = new Map(clients.map(({ name, address: at }) => [name, at]));
  const measured = new Map();
  for (const { processor_name: processor, metric_name: name, processor_version: version } of metrics) measured.set(processor, { ...measured.get(processor), [name]: version });
  const lines = [...new Set(stations.map(({ group }) => group))]; // A line stays together, in the order of the settings.
  const sorted = [...stations].sort((a, b) => lines.indexOf(a.group) - lines.indexOf(b.group));
  return sorted.map((station) => {
    const { client, remote_path: remote, path } = known.get(station.key) ?? station;
    return { ...station, line: station.group ?? "", device: client ? (addresses.get(client) ?? client) : HERE, folder: client ? remote : path, metrics: Object.keys(measured.get(station.processor) ?? {}), metricVersion: measured.get(station.processor) };
  });
}

const isWrong = ({ state }) => ["failing", "silent", "unreachable"].includes(state);

const plain = (text) => text.toLowerCase().replaceAll("_", " ");

/** The routes that have every word of a text somewhere in their names. */
export function fitting(routes, text = "") {
  const wanted = plain(text).split(/\s+/).filter(Boolean);
  if (!wanted.length) return routes;
  return routes.filter(({ name, line, device, folder, processor, metrics }) => {
    const all = plain([name, line, device, folder, processor, ...metrics].join(" "));
    return wanted.every((word) => all.includes(word));
  });
}

/** Every name of a kind with its number of folders, in the order of the settings: [{ name, folders }] */
export function entriesOf(routes, of) {
  const found = new Map();
  for (const name of routes.flatMap(of)) found.set(name, (found.get(name) ?? 0) + 1);
  return [...found].map(([name, folders]) => ({ name, folders }));
}

/** The field stays the same element while the page is drawn again, so that typing goes on. */
const field = h("input", { id: "connections-text", type: "search", placeholder: "Filter", "aria-label": "Filter", autocomplete: "off", spellcheck: "false" });
let changeText = () => {};
field.addEventListener("input", () => changeText(field.value));

function finder(params) {
  const text = params.text ?? "";
  if (field.value.trim() !== text) field.value = text;
  changeText = (value) => {
    history.replaceState(null, "", address("connections", { ...params, text: value.trim(), all: null }));
    dispatchEvent(new HashChangeEvent("hashchange"));
  };
  return h("div", { class: "finder" }, field);
}

const list = ({ key, many, say }, names, chosen, text) =>
  h(
    "nav",
    { class: "scroll browse-list", "aria-label": many, "data-content": key },
    names.map(({ name, folders }) => h("a", { href: to(key, name, text), "aria-current": name === chosen.name && "true" }, h("span", null, say(name)), h("span", { class: "num muted" }, count(folders)))),
  );

/** All that belongs to the chosen one: what it is connected to, and its folders. */
function detail(kind, name, own, kinds, params) {
  const shown = params.all ? own : own.slice(0, MOST_ROWS);
  const hasDevices = kind.key !== "device" && entriesOf(own, ({ device }) => [device]).length > 1;
  const page = { processor: address("processors", { processor: name }), metric: address("metrics", { metric: name, processor: own[0].processor, version: own[0].metricVersion?.[name] }) }[kind.key];
  return h(
    "section",
    { class: "browse-detail", "aria-label": kind.say(name) },
    h("p", { class: "browse-back" }, h("a", { href: to(kind.key, null, params.text) }, kind.many)),
    h("div", { class: "browse-title" }, h("h2", null, kind.say(name)), page && h("a", { class: "button", href: page }, kind.key === "metric" ? "Compare stations" : "Results")),
    h(
      "dl",
      { class: "belongs" },
      kinds.filter((other) => other !== kind).map((other) => {
        const names = entriesOf(own, other.of).sort((a, b) => b.folders - a.folders);
        const most = params.all ? names.length : MOST_NAMES;
        return names.length > 0 && h("div", null, h("dt", null, names.length === 1 ? other.one : other.many), h("dd", null, names.slice(0, most).map((one) => h("a", { href: to(other.key, one.name) }, other.say(one.name), names.length > 1 && h("span", { class: "muted" }, ` ${count(one.folders)}`))), names.length > most && h("a", { class: "muted", href: address("connections", { ...params, by: kind.key, name, all: "1" }) }, `${count(names.length - most)} more`)));
      }),
    ),
    h("h3", null, plural(own.length, "folder")),
    shown.map((route) => row(route, kind.key, hasDevices)),
    own.length > shown.length && h("p", { class: "routes-more" }, h("a", { class: "button", href: address("connections", { ...params, by: kind.key, name, all: "1" }) }, `Show all ${count(own.length)}`)),
  );
}

const row = (route, by, hasDevice) =>
  h(
    "div",
    { class: `route ${hasDevice ? "has-device" : ""} ${by === "processor" ? "" : "has-processor"}` },
    h("span", { class: "route-name" }, h("a", { class: "covers", href: stationAddress(route) }, h("span", { class: isWrong(route) && "needs" }, words(route.name))), by !== "line" && route.line && h("span", { class: "muted" }, words(route.line))),
    hasDevice && h("span", { class: "route-device" }, route.device),
    h("span", { class: "route-folder mono", title: route.folder }, h("bdi", null, route.folder)), // The end of a path says more than its beginning.
    by !== "processor" && h("span", { class: "route-processor" }, h("a", { href: to("processor", route.processor) }, words(route.processor))),
    h("span", { class: "num" }, plural(route.files, "file")),
  );
