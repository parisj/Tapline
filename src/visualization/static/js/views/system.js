/** Is everything the pipeline depends on working? */

import { get } from "../api.js";
import { h } from "../dom.js";
import { bytes, count } from "../format.js";
import { heading, notice, table } from "../parts.js";

const STATES = { up: ["Up", null], down: ["Down", "danger"], unknown: ["Unknown", "muted"] };
const AUDIT = {
  valid: "The stored event history is complete and unchanged.",
  invalid: "The stored event history was changed or is damaged.",
  kafka_only: "Events are in Kafka but are not stored yet, so their history cannot be verified.",
  no_events: "No event history is stored, so there is nothing to verify.",
};

export const title = () => "System";

export async function load() {
  const [status, buckets, audit] = await Promise.all([get("status"), get("buckets"), get("audit/verify")]);
  return { status, buckets, audit };
}

export function render({ status, buckets, audit }) {
  return [
    heading("System"),
    section("Services", status.ok ? services(status.data.services) : notice("The dashboard server does not answer.")),
    section("Storage", buckets.ok ? storage(buckets.data.buckets) : notice("The storage does not answer.")),
    section(
      "Audit log",
      audit.ok
        ? h("p", { class: audit.data.status === "invalid" ? "danger" : "muted" }, AUDIT[audit.data.status])
        : notice("The storage does not answer, so the history cannot be verified."),
    ),
  ];
}

const section = (name, content) => h("section", null, h("h2", null, name), content);

const services = (rows) =>
  table(
    "Services",
    [
      { name: "Service", cell: ({ name, url }) => (url ? h("a", { href: url, target: "_blank", rel: "noreferrer" }, name) : name) },
      { name: "State", cell: ({ state }) => h("span", { class: STATES[state][1] }, STATES[state][0]) },
      { name: "Detail", cell: ({ detail }) => h("span", { class: "muted" }, detail) },
    ],
    rows,
  );

const atLeast = (text, truncated) => (truncated ? `more than ${text}` : text);

const storage = (rows) =>
  table(
    "Storage",
    [
      { name: "Bucket", cell: ({ name }) => name },
      { name: "Objects", num: true, cell: ({ object_count, truncated }) => atLeast(count(object_count), truncated) },
      { name: "Size", num: true, cell: ({ total_size_bytes, truncated }) => atLeast(bytes(total_size_bytes), truncated) },
    ],
    rows,
  );
