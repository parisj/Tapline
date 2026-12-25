/** What is connected to what: from the devices and folders to the processors, and to what these measure. */

import { failure, get } from "../api.js";
import { linesOf, stationAddress } from "../board.js";
import { h, svg } from "../dom.js";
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
  return [head, map(stations, setup.data, metrics?.data?.metrics ?? [], open)];
}

const about = ({ folders, clients }) => `${plural(folders.length, "folder")} on ${plural(clients.length + 1, "device")}`;

/** The lines between two columns: [{ from, to, folders }], from a line or a folder to its processor. */
export function connections(lines, isOpen) {
  return lines.flatMap((line) => {
    if (isOpen(line)) return line.stations.map(({ key, processor, state }) => ({ from: `folder ${key}`, to: `processor ${processor}`, folders: 1, states: [state] }));
    const byProcessor = new Map();
    for (const { processor, state } of line.stations) byProcessor.set(processor, [...(byProcessor.get(processor) ?? []), state]);
    return [...byProcessor].map(([processor, states]) => ({ from: `line ${line.key}`, to: `processor ${processor}`, folders: states.length, states }));
  });
}

/** Everything that is connected to one place, in both directions, with the lines on the way. */
export function connectedTo(place, all) {
  const places = new Set([place]);
  for (const [near, far] of [["from", "to"], ["to", "from"]]) {
    let reached = [place];
    while (reached.length) {
      const next = all.filter((one) => reached.includes(one[near])).map((one) => one[far]);
      reached = next.filter((one) => !places.has(one));
      for (const one of reached) places.add(one);
    }
  }
  return places;
}

const isWrong = (state) => ["failing", "silent", "unreachable"].includes(state);

function map(stations, { clients, folders }, metrics, open) {
  const hasLines = stations.length > FEW;
  const lines = linesOf(stations);
  const isOpen = (line) => !hasLines || line.key === open;
  const devices = new Map(clients.map((client) => [client.name, client]));
  const deviceOf = new Map(folders.map(({ key, client }) => [key, client]));
  const processors = [...new Set(stations.map(({ processor }) => processor))];
  const measured = processors.flatMap((processor) => metrics.filter((metric) => metric.processor_name === processor));
  const nameOf = ({ processor_name: processor, processor_version: version, metric_name: metric }) => `metric ${processor} ${version} ${metric}`;
  const edges = [...connections(lines, isOpen), ...measured.map((metric) => ({ from: `processor ${metric.processor_name}`, to: nameOf(metric), folders: 0, states: [] }))];
  const at = (place, ...content) => h("li", { "data-place": place }, content);

  const folder = (station) =>
    at(
      `folder ${station.key}`,
      h("a", { class: "node", href: stationAddress(station) }, h("span", { class: isWrong(station.state) && "needs" }, words(station.name)), h("span", { class: "muted mono" }, station.path)),
      h("span", { class: "goes-to muted" }, words(station.processor)),
    );
  const line = (one) => {
    const device = devices.get(deviceOf.get(one.stations[0].key));
    const wrong = one.stations.filter(({ state }) => isWrong(state)).length;
    const uses = connections([one], () => false).map(({ to, folders: n }) => `${words(to.slice("processor ".length))} ${count(n)}`);
    return [
      at(
        `line ${one.key}`,
        h("a", { class: "node is-line", href: address("connections", { open: isOpen(one) ? null : one.key }), "aria-expanded": String(isOpen(one)) }, h("span", { class: wrong > 0 && "needs" }, words(one.name)), h("span", { class: "muted" }, `${plural(one.stations.length, "folder")} on ${device?.address ?? "this machine"}`)),
        h("span", { class: "goes-to muted" }, uses.join(", ")),
      ),
      isOpen(one) && one.stations.map(folder),
    ];
  };

  const wires = svg("svg", { class: "wires", "aria-hidden": "true" });
  const chart = h(
    "div",
    { class: "connections" },
    wires,
    h("section", { "aria-label": "Folders" }, h("h2", null, "Folders"), h("ul", null, hasLines ? lines.map(line) : stations.map(folder))),
    h("section", { "aria-label": "Processors" }, h("h2", null, "Processors"), h("ul", null, processors.map((name) => at(`processor ${name}`, h("span", { class: "node" }, processorLink(name), h("span", { class: "muted" }, plural(stations.filter(({ processor }) => processor === name).length, "folder"))))))),
    h("section", { "aria-label": "Measurements" }, h("h2", null, "Measurements"), h("ul", null, measured.map((metric) => at(nameOf(metric), h("a", { class: "node", href: addressOf(metric, "24h") }, h("span", null, words(metric.metric_name)), h("span", { class: "muted goes-from" }, words(metric.processor_name))))))),
  );
  new ResizeObserver(() => draw(chart, wires, edges)).observe(chart);
  const light = (event) => mark(chart, event.type === "pointerleave" || event.type === "focusout" ? null : event.target.closest("[data-place]")?.dataset.place, edges);
  for (const type of ["pointerover", "pointerleave", "focusin", "focusout"]) chart.addEventListener(type, light);
  return chart;
}

/** Draws each connection as a curve. How thick it is says how many folders it stands for. */
function draw(chart, wires, edges) {
  const box = chart.getBoundingClientRect();
  const places = new Map([...chart.querySelectorAll("[data-place]")].map((one) => [one.dataset.place, one.querySelector(".node").getBoundingClientRect()]));
  wires.setAttribute("viewBox", `0 0 ${box.width} ${box.height}`);
  wires.replaceChildren(
    ...edges.flatMap(({ from, to, folders, states }) => {
      const [a, b] = [places.get(from), places.get(to)];
      if (!a || !b) return [];
      const [x1, y1, x2, y2] = [a.right - box.left, a.top + a.height / 2 - box.top, b.left - box.left, b.top + b.height / 2 - box.top];
      const middle = (x1 + x2) / 2;
      const wire = svg("path", { class: states.some(isWrong) ? "is-wrong" : null, "stroke-width": 1.25 + Math.min(6, Math.max(0, folders - 1) * 0.9), d: `M${x1} ${y1}C${middle} ${y1} ${middle} ${y2} ${x2} ${y2}` });
      Object.assign(wire.dataset, { from, to });
      return [wire];
    }),
  );
}

function mark(chart, place, edges) {
  chart.classList.toggle("is-marked", Boolean(place));
  const places = place ? connectedTo(place, edges) : new Set();
  for (const one of chart.querySelectorAll("[data-place]")) one.classList.toggle("is-on", places.has(one.dataset.place));
  for (const wire of chart.querySelectorAll(".wires path")) wire.classList.toggle("is-on", places.has(wire.dataset.from) && places.has(wire.dataset.to));
}
