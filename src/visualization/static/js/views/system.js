/** Is everything the pipeline depends on working? */

import { failure, get } from "../api.js";
import { h } from "../dom.js";
import { bytes, count } from "../format.js";
import { heading, loading, notice, part, table } from "../parts.js";

const STATES = { up: ["Up", null], down: ["Down", "danger"], unknown: ["Unknown", "warning"] };

export const title = () => "System";

export const load = () => ({ status: get("status"), buckets: get("buckets") });

export const render = ({ status, buckets }) => [
  heading("System"),
  section("Services", status, "The services are", ({ services }) => serviceTable(services)),
  section("Storage", buckets, "The buckets are", ({ buckets: rows }) => [
    rows.some(({ object_count }) => object_count === null) && notice("The storage does not answer, so its size is unknown."),
    storageTable(rows),
  ]),
];

function section(name, result, subject, show) {
  const content = !result ? loading() : result.ok ? show(result.data) : notice(failure(result, subject));
  return part(name, null, content);
}

const serviceTable = (rows) =>
  table(
    "Services",
    [
      { name: "Service", cell: ({ name, url }) => (url ? h("a", { href: url, target: "_blank", rel: "noreferrer" }, name) : name) },
      { name: "State", cell: ({ state }) => h("span", { class: `state ${state} ${STATES[state][1] ?? ""}` }, h("i"), STATES[state][0]) },
      { name: "Detail", cell: ({ detail }) => h("span", { class: "muted" }, detail) },
    ],
    rows,
  );

const atLeast = (text, truncated) => (truncated ? `more than ${text}` : text);

const storageTable = (rows) =>
  table(
    "Storage",
    [
      { name: "Bucket", cell: ({ name }) => name },
      { name: "Objects", num: true, cell: ({ object_count, truncated }) => atLeast(count(object_count), truncated) },
      { name: "Size", num: true, cell: ({ total_size_bytes, truncated }) => atLeast(bytes(total_size_bytes), truncated) },
    ],
    rows,
  );
