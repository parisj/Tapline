/** What is connected to what: choose a device, a line, a processor or a metric, and see everything that belongs to it. */

import { failure, get } from "../api.js";
import { stationAddress } from "../board.js";
import { h } from "../dom.js";
import { count, plural, words } from "../format.js";
import { empty, heading, loading, notice, processorLink, select } from "../parts.js";
import { address } from "../router.js";

const DAY = 1440;
const MOST_ROWS = 100;
const HERE = "This machine";

/** What is chosen narrows what is there already, so nothing is asked for again. */
export const local = ["device", "line", "processor", "metric", "text", "all"];

export const title = () => "Connections";

export const load = () => ({ setup: get("setup"), facility: get("stations", { range: "1h" }), metrics: get("metrics", { time_range: DAY }) });

export function render({ setup, facility, metrics }, params) {
  const head = heading("Connections", finder(params));
  if (!setup || !facility) return [head, loading()];
  if (!setup.ok) return [head, notice(failure(setup, "The settings are"))];
  if (!facility.ok) return [head, notice(failure(facility, "The stations are"))];
  const routes = routesOf(facility.data.stations, setup.data, metrics?.data?.metrics ?? []);
  if (!routes.length) return [head, empty("No folder is watched yet.")];
  return [head, facets(routes, params), list(routes, params)];
}

/** One route per folder: where it is, which processor it goes to, and what is measured there. */
export function routesOf(stations, { folders, clients }, metrics) {
  const known = new Map(folders.map((folder) => [folder.key, folder]));
  const addresses = new Map(clients.map(({ name, address: at }) => [name, at]));
  const measured = new Map();
  for (const { processor_name: processor, metric_name: name } of metrics) measured.set(processor, new Set([...(measured.get(processor) ?? []), name]));
  const lines = [...new Set(stations.map(({ group }) => group))]; // A line stays together, in the order of the settings.
  const sorted = [...stations].sort((a, b) => lines.indexOf(a.group) - lines.indexOf(b.group));
  return sorted.map((station) => {
    const { client, remote_path: remote, path } = known.get(station.key) ?? station;
    return { ...station, line: station.group ?? "", device: client ? (addresses.get(client) ?? client) : HERE, folder: client ? remote : path, metrics: [...(measured.get(station.processor) ?? [])] };
  });
}

const FACETS = [
  ["device", "Device", "All devices", ({ device }) => [device], (name) => name],
  ["line", "Line", "All lines", ({ line }) => (line ? [line] : []), words],
  ["processor", "Processor", "All processors", ({ processor }) => [processor], words],
  ["metric", "Metric", "All metrics", ({ metrics }) => metrics, words],
];

const isWrong = ({ state }) => ["failing", "silent", "unreachable"].includes(state);

/** The routes that fit to everything that is chosen. except: a facet that is not asked, so that it shows its other entries. */
export function fitting(routes, chosen, except = null) {
  const wanted = (chosen.text ?? "").toLowerCase().replaceAll("_", " ").split(/\s+/).filter(Boolean);
  return routes.filter((route) => {
    if (!FACETS.every(([key, , , of]) => key === except || !chosen[key] || of(route).includes(chosen[key]))) return false;
    const all = [route.name, route.line, route.device, route.folder, route.processor, ...route.metrics].join(" ").toLowerCase().replaceAll("_", " ");
    return wanted.every((word) => all.includes(word));
  });
}

/** The entries of a facet: [{ name, folders }], those with the most folders first. */
export function entriesOf(routes, of) {
  const found = new Map();
  for (const name of routes.flatMap(of)) found.set(name, (found.get(name) ?? 0) + 1);
  return [...found].map(([name, folders]) => ({ name, folders })).sort((a, b) => b.folders - a.folders);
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

function facets(routes, params) {
  const to = (key, value) => address("connections", { ...params, all: null, [key]: params[key] === value ? null : value });
  const shown = FACETS.map(([key, label, every, of, name]) => ({ key, label, every, name, entries: entriesOf(fitting(routes, params, key), of) })).filter(({ key, entries }) => entries.length || params[key]);
  return [
    h("section", { class: "facets", "aria-label": "Choose" }, shown.map((facet) => column(facet, params[facet.key], to))),
    h(
      "div",
      { class: "facets-small" },
      shown.map(({ key, label, every, name, entries }) => select(`facet-${key}`, label, [["", every], ...entries.map((one) => [one.name, `${name(one.name)} (${one.folders})`])], params[key] ?? "", (value) => (location.hash = address("connections", { ...params, all: null, [key]: value })))),
    ),
  ];
}

/** One facet as a list. The line below a name is as long as its share of the folders. */
function column({ key, label, name, entries }, chosen, to) {
  const most = Math.max(1, ...entries.map(({ folders }) => folders));
  return h(
    "div",
    { class: "facet", role: "group", "aria-label": label },
    h("h2", null, label, h("span", { class: "muted" }, count(entries.length))),
    h(
      "ul",
      { class: "scroll", "data-content": key },
      entries.map((one) => {
        const link = h("a", { href: to(key, one.name), "aria-current": one.name === chosen && "true", title: name(one.name) }, h("span", null, name(one.name)), h("span", { class: "num" }, count(one.folders)));
        link.style.setProperty("--share", String(one.folders / most));
        return h("li", null, link);
      }),
    ),
  );
}

function list(routes, params) {
  const found = fitting(routes, params);
  const isChosen = local.some((key) => key !== "all" && params[key]);
  const shown = params.all ? found : found.slice(0, MOST_ROWS);
  return h(
    "section",
    { class: "routes", "aria-label": "Folders" },
    h("p", { class: "routes-about muted" }, isChosen ? [`${count(found.length)} of ${plural(routes.length, "folder")}`, h("a", { class: "link", href: address("connections") }, "Show all")] : plural(routes.length, "folder")),
    h("div", { class: "route route-names muted", "aria-hidden": "true" }, ["Station", "Device", "Folder", "Processor", "Metrics", "Files, 1 h"].map((name) => h("span", null, name))),
    shown.map(row),
    found.length > shown.length && h("p", { class: "routes-more" }, h("a", { class: "button", href: address("connections", { ...params, all: "1" }) }, `Show all ${count(found.length)}`)),
    !found.length && h("p", { class: "muted" }, "Nothing fits to this choice."),
  );
}

const row = (route) =>
  h(
    "div",
    { class: "route" },
    h("span", { class: "route-name" }, h("a", { class: "covers", href: stationAddress(route) }, h("span", { class: isWrong(route) && "needs" }, words(route.name))), route.line && h("span", { class: "muted" }, words(route.line))),
    h("span", { class: "route-device" }, route.device),
    h("span", { class: "route-folder mono", title: route.folder }, route.folder),
    h("span", { class: "route-processor" }, processorLink(route.processor)),
    h(
      "span",
      { class: "route-measures", title: route.metrics.map(words).join(", ") },
      route.metrics.map((metric) => h("a", { href: address("connections", { metric }) }, words(metric))),
    ),
    h("span", { class: "num" }, count(route.files)),
  );
