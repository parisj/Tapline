/** Is everything the pipeline depends on working? */

import { failure, get } from "../api.js";
import { h } from "../dom.js";
import { bytes, count } from "../format.js";
import { heading, loading, notice, part, table } from "../parts.js";

const STATES = { up: ["Up", null], down: ["Down", "danger"], unknown: ["Unknown", "warning"] };
const AUDIT = {
  valid: "The stored events match their hashes, and none is missing.",
  invalid: "The stored event history was changed or is damaged.",
  unknown: "The stored event history could not be read completely, so it is not verified.",
  kafka_only: "Events are in Kafka but are not stored yet, so their history cannot be verified.",
  no_events: "No event history is stored, so there is nothing to verify.",
};

export const title = () => "System";

export const load = () => ({ status: get("status"), buckets: get("buckets"), audit: get("audit/verify") });

export const render = ({ status, buckets, audit }) => [
  heading("System"),
  section("Services", "What the pipeline needs to work. Each is asked directly.", status, "The services are", ({ services }) => serviceTable(services)),
  section("Storage", "Results and summaries. Nothing is deleted automatically, unless minio.toml says so.", buckets, "The buckets are", ({ buckets: rows }) => [
    rows.some(({ object_count }) => object_count === null) && notice("The storage does not answer, so its size is unknown."),
    storageTable(rows),
  ]),
  section("Event history", "Whether the stored events of the tasks are complete and unchanged.", audit, "The event history is", (result) =>
    h("p", { class: result.status === "invalid" ? "danger" : null }, AUDIT[result.status]),
  ),
];

function section(name, about, result, subject, show) {
  const content = !result ? loading() : result.ok ? show(result.data) : notice(failure(result, subject));
  return part(name, h("p", null, about), content);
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
