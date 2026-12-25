/** What is connected to what, as a table: folders by line and device on the left, processors with what they measure on top. */

import { failure, get } from "../api.js";
import { linesOf, stationAddress } from "../board.js";
import { h } from "../dom.js";
import { count, plural, words } from "../format.js";
import { addressOf } from "../measured.js";
import { empty, heading, loading, notice, processorLink } from "../parts.js";
import { address } from "../router.js";

const FEW = 12; // as many folders are shown one by one, more are gathered by line until somebody opens it
const DAY = 1440;

export const title = () => "Connections";

export const load = () => ({ setup: get("setup"), facility: get("stations", { range: "1h" }), metrics: get("metrics", { time_range: DAY }) });

export function render({ setup, facility, metrics }, { open }) {
  const head = heading("Connections", null, null, null, setup?.ok && about(setup.data));
  if (!setup || !facility) return [head, loading()];
  if (!setup.ok) return [head, notice(failure(setup, "The settings are"))];
  if (!facility.ok) return [head, notice(failure(facility, "The stations are"))];
  const { stations } = facility.data;
  if (!stations.length) return [head, empty("No folder is watched yet.")];
  return [head, matrix(stations, setup.data, metrics?.data?.metrics ?? [], open)];
}

const about = ({ folders, clients }) => `${plural(folders.length, "folder")} on ${plural(clients.length + 1, "device")}`;

const isWrong = ({ state }) => ["failing", "silent", "unreachable"].includes(state);

/** Which stations of a line each processor works for: one list per processor, in the given order. */
export const usesOf = (stations, processors) => processors.map((processor) => stations.filter((station) => station.processor === processor));

function matrix(stations, { clients, folders }, metrics, open) {
  const hasLines = stations.length > FEW;
  const processors = [...new Set(stations.map(({ processor }) => processor))];
  const addresses = new Map(clients.map((client) => [client.name, client.address]));
  const devices = new Map(folders.map(({ key, client }) => [key, client ? (addresses.get(client) ?? client) : "This machine"]));
  const folder = (station) => folderRow(station, processors, devices.get(station.key), hasLines);
  const rows = hasLines
    ? linesOf(stations).flatMap((line) => [lineRow(line, processors, devices, line.key === open), ...(line.key === open ? line.stations.map(folder) : [])])
    : stations.map(folder);
  const table = h(
    "table",
    { class: "matrix" },
    h("thead", null, h("tr", null, h("th", { scope: "col" }, hasLines ? "Line" : "Folder"), h("th", { scope: "col", class: "device" }, "Device and folder"), processors.map((name) => column(name, metrics)))),
    h("tbody", null, rows),
  );
  followColumn(table);
  return h("div", { class: "scroll matrix-around", role: "region", "aria-label": "Connections", tabindex: "0" }, table);
}

/** A processor, and below its name what it measures. */
const column = (name, metrics) =>
  h(
    "th",
    { scope: "col" },
    processorLink(name),
    h("ul", { class: "measures" }, metrics.filter((metric) => metric.processor_name === name).map((metric) => h("li", null, h("a", { href: addressOf(metric, "24h") }, words(metric.metric_name))))),
  );

function lineRow({ key, name, stations }, processors, devices, isOpen) {
  const own = [...new Set(stations.map((station) => devices.get(station.key)))];
  return h(
    "tr",
    { class: "matrix-line" },
    h("th", { scope: "row" }, h("a", { href: address("connections", { open: isOpen ? null : key }), "aria-expanded": String(isOpen) }, words(name))),
    h("td", { class: "device muted" }, own.join(", ")),
    usesOf(stations, processors).map((some, i) => h("td", null, some.length ? amount(some, words(processors[i])) : nothing())),
  );
}

/** Where nothing meets, a faint point keeps the eye in its row and column. */
const nothing = () => h("span", { class: "no-meeting", "aria-hidden": "true" });

/** How many folders, and whether one of them needs somebody. */
const amount = (stations, processor) => {
  const wrong = stations.filter(isWrong).length;
  const said = `${plural(stations.length, "folder")} to ${processor}${wrong ? `, ${count(wrong)} with a problem` : ""}`;
  return h("span", { class: `meets ${wrong ? "needs" : ""}`, role: "img", "aria-label": said, title: said, "data-name": processor }, count(stations.length));
};

function folderRow(station, processors, device, isBelow) {
  return h(
    "tr",
    { class: isBelow ? "matrix-folder" : null },
    h("th", { scope: "row" }, h("a", { href: stationAddress(station) }, h("span", { class: isWrong(station) && "needs" }, words(station.name)))),
    h("td", { class: "device muted" }, !isBelow && [device, " "], h("span", { class: "mono" }, station.path)),
    processors.map((name) => h("td", null, name !== station.processor ? nothing() : h("span", { class: `meets is-one ${isWrong(station) ? "is-wrong" : ""}`, role: "img", "aria-label": words(name), title: words(name), "data-name": words(name) }))),
  );
}

/** The column below the pointer is lit, as the row is. So both names of a meeting point are found at once. */
function followColumn(table) {
  let lit = -1;
  const light = (index) => {
    if (index === lit) return;
    for (const row of table.rows) {
      row.cells[lit]?.classList.remove("is-lit");
      if (index > 1) row.cells[index]?.classList.add("is-lit");
    }
    lit = index;
  };
  table.addEventListener("pointerover", ({ target }) => light(target.closest("th, td")?.cellIndex ?? -1));
  table.addEventListener("pointerleave", () => light(-1));
}
