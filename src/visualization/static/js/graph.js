/** The pipeline as a graph: which directory feeds which processor, and what came out last. */

import { artifactPath } from "./api.js";
import { sparkline } from "./charts.js";
import { h, svg } from "./dom.js";
import { count, duration, plural } from "./format.js";
import { breakable, when } from "./parts.js";
import { address } from "./router.js";
import { streamOf } from "./streams.js";

const ROW = 84;
const DIRECTORY = 40;

/** Rows from top to bottom. A row grows with the directories it has to hold. */
export function arrange(processors) {
  let top = 0;
  const rows = processors.map((processor) => {
    const { directories } = processor;
    const height = Math.max(ROW, directories.length * DIRECTORY);
    const middle = top + height / 2;
    const first = middle - ((directories.length - 1) * DIRECTORY) / 2;
    const row = {
      ...processor,
      top,
      height,
      middle,
      directories: directories.map((directory, i) => ({ ...directory, middle: first + i * DIRECTORY })),
    };
    top += height;
    return row;
  });
  return { rows, height: top };
}

/** A connector that leaves and arrives horizontally. */
export function curve(x1, y1, x2, y2) {
  if (y1 === y2) return `M${x1} ${y1}H${x2}`;
  const half = (x1 + x2) / 2;
  return `M${x1} ${y1}C${half} ${y1} ${half} ${y2} ${x2} ${y2}`;
}

/** latest: processor name -> its most recent task; undefined while loading, null when it cannot be read */
export function graph(processors, streams, latest) {
  const { rows, height } = arrange(processors);
  const place = (element, middle) => {
    element.style.top = `${middle}px`;
    return element;
  };
  const wires = h("div", { class: "wires", "aria-hidden": "true" });
  const nodes = rows.flatMap((row) => [
    row.directories.map((directory) =>
      place(h("div", { class: "node directory", title: directory.path }, h("span", { class: "mono" }, directory.path)), directory.middle),
    ),
    place(processorNode(row, streams[row.name]), row.middle),
    place(resultNode(row.name, latest && (latest.get(row.name) ?? null), latest === null), row.middle),
  ]);
  const body = h("div", { class: "nodes" }, wires, nodes);
  body.style.height = `${height}px`;
  new ResizeObserver(() => connect(body, wires, rows, height)).observe(body);
  return h(
    "section",
    { class: "graph", "aria-label": "Pipeline" },
    h("div", { class: "columns", "aria-hidden": "true" }, h("span", null, "Directory"), h("span", null, "Processor"), h("span", null, "Latest result")),
    body,
  );
}

function connect(body, wires, rows, height) {
  const width = body.clientWidth;
  const edge = (selector, side) => {
    const node = body.querySelector(selector);
    if (!node || !node.offsetWidth) return null;
    return node.offsetLeft + (side === "right" ? node.offsetWidth : 0);
  };
  const [from, to, out, end] = [edge(".directory", "right"), edge(".processor", "left"), edge(".processor", "right"), edge(".result", "left")];
  const lines = rows.flatMap(({ middle, directories }) => [
    ...(from === null ? [] : directories.map((directory) => curve(from, directory.middle, to, middle))),
    ...(end === null ? [] : [curve(out, middle, end, middle)]),
  ]);
  const ports = rows.flatMap(({ middle, directories }) => [
    ...(from === null ? [] : [...directories.map((directory) => [from, directory.middle]), [to, middle]]),
    ...(end === null ? [] : [[out, middle], [end, middle]]),
  ]);
  wires.replaceChildren(
    svg(
      "svg",
      { width, height, viewBox: `0 0 ${width} ${height}` },
      lines.map((d) => svg("path", { d })),
      ports.map(([cx, cy]) => svg("circle", { cx, cy, r: 2.5 })),
    ),
  );
}

function processorNode({ name, completed, failed, duration_ms: time }, values = []) {
  const facts = [
    `${count(completed)} completed`,
    failed !== 0 && h("span", { class: failed > 0 && "danger" }, `${count(failed)} failed`),
    duration(time),
  ];
  return h(
    "a",
    { class: `node processor ${streamOf(name)}`, href: address("tasks", { processor: name }) },
    h("span", { class: "name" }, h("i"), h("span", null, breakable(name))),
    h("span", { class: "facts" }, facts.filter(Boolean).map((fact) => h("span", null, fact))),
    sparkline(values, `Tasks of ${name}`),
  );
}

function resultNode(name, task, isUnknown) {
  if (!task) return h("div", { class: "node result none" }, h("span", null, task === undefined ? "Loading" : isUnknown ? "Unknown" : "No result yet"));
  const image = task.artifacts.find(({ mime }) => mime?.startsWith("image/"));
  return h(
    "a",
    { class: "node result", href: address("tasks", { processor: name, task: task.task_id, file: image?.key }) },
    image
      ? h("img", { src: `/api/thumbnail/${artifactPath(image)}`, alt: "", width: 88, height: 60 })
      : h("span", { class: "file", "aria-hidden": "true" }, task.artifacts[0]?.name.split(".").at(-1) ?? ""),
    h("span", { class: "about" }, h("span", null, image?.name ?? task.artifacts[0]?.name), h("span", { class: "muted" }, plural(task.artifacts.length, "file"), ", ", when(task.timestamp))),
  );
}
