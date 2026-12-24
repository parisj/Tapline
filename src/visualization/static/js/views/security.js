/** Is what is stored still what was stored? Three parts, each checked by its hashes. */

import { failure, get } from "../api.js";
import { h } from "../dom.js";
import { bytes, count } from "../format.js";
import { block, breakable, copyable, heading, loading, notice, processorLink, table, when } from "../parts.js";
import { address } from "../router.js";
import { session } from "../session.js";

/** What a part reports, in a word, and the colour of its state. */
const STATES = {
  valid: ["Intact", "up"],
  invalid: ["Changed", "down"],
  incomplete: ["Incomplete", "unknown"],
  checking: ["Checking", ""],
  unknown: ["Unknown", "unknown"],
  no_files: ["Nothing stored", ""],
  no_events: ["Nothing stored", ""],
  no_entries: ["Nothing stored", ""],
  not_covered: ["Without hashes", ""],
};

export const title = () => "Security";

export const load = () => ({ integrity: get("integrity"), current: session() });

/** Whether looking needs a user. It is said here, because nobody else would notice that it does not. */
const access = (isClosed) => h("span", { class: `state access ${isClosed ? "up" : "open"}` }, h("i"), isClosed ? "Only users can look" : "Everybody can look");

export function render({ integrity: answer, current }) {
  const head = heading("Security", current?.ok && access(current.data.needs_sign_in));
  if (!answer) return [head, loading()];
  if (!answer.ok) return [head, notice(failure(answer, "The integrity is"))];
  const { files, events, changes } = answer.data;
  return [
    head,
    h(
      "div",
      { class: "panels three" },
      panel("Stored files", files, [["Checked", `${count(files.checked)} of ${count(files.files)}`], ["Size", bytes(files.bytes)], ["Last check", when(files.newest_check_at)]], progress(files)),
      panel("Event history", events, [["Events", count(events.events)], ["Missing", count(events.missing_events)], ...(events.old_events ? [["In the old format", count(events.old_events)]] : []), ["Newest", when(events.newest_at)]], newest(events)),
      panel("Log of changes", changes, [["Entries", count(changes.entries)], ...(changes.old_entries ? [["Without a hash", count(changes.old_entries)]] : []), ["Newest", when(changes.newest_at)]], newest(changes)),
    ),
    problems({ files, events, changes }),
    files.recent?.length > 0 && block("Newest files", recent(files.recent)),
  ];
}

const state = (status) => {
  const [text, look] = STATES[status] ?? STATES.unknown;
  return h("span", { class: `state ${look}` }, h("i"), text);
};

const panel = (name, { status }, facts, more) =>
  h(
    "section",
    { class: "panel", "aria-label": name },
    h("header", null, h("h2", null, name), state(status)),
    h("dl", { class: "readout" }, facts.map(([label, value]) => h("div", null, h("dt", null, label), h("dd", null, value)))),
    more,
  );

const progress = ({ files, checked }) => (files ? h("progress", { max: files, value: checked, "aria-label": "Checked files" }) : null);

/** The end of a chain stands for everything before it. Noted elsewhere, it shows later whether all of it was replaced. */
const newest = ({ newest_hash: hash }) => (hash ? h("div", null, h("div", { class: "muted aside" }, "Newest hash, SHA-256"), copyable(hash)) : null);

const taskLink = ({ task_id: task, name }) => (!name ? "" : task ? h("a", { href: address("files", { file: task }) }, breakable(name)) : breakable(name));

function problems({ files, events, changes }) {
  const rows = [
    ...files.problems.map((file) => ({ part: "Stored files", where: taskLink(file), text: file.problem })),
    ...events.problems.map((text) => ({ part: "Event history", text })),
    ...changes.problems.map((text) => ({ part: "Log of changes", text })),
  ];
  if (!rows.length) return null;
  return block(
    null,
    table(
      "Problems",
      [
        { name: "Problem", cell: ({ text }) => h("span", { class: "danger" }, text) },
        { name: "In", cell: ({ part }) => part },
        { name: "File", cell: ({ where }) => where ?? "" },
      ],
      rows,
    ),
  );
}

const MATCH = new Map([[true, ["Matches", "up"]], [false, ["Differs", "down"]], [null, ["Waiting", ""]]]);

const recent = (rows) =>
  table(
    "Newest files",
    [
      { name: "File", cell: taskLink },
      { name: "Processor", wide: true, cell: ({ processor_name: name }) => (name ? processorLink(name) : "") },
      { name: "SHA-256", cell: ({ hash }) => h("code", { class: "hash" }, hash) },
      { name: "Size", num: true, wide: true, cell: ({ size }) => bytes(size) },
      { name: "Stored", wide: true, cell: ({ stored_at: at }) => when(at) },
      {
        name: "Hash",
        cell: ({ matches }) => {
          const [text, look] = MATCH.get(matches ?? null);
          return h("span", { class: `state ${look}` }, h("i"), text);
        },
      },
    ],
    rows,
  );
