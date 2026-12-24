/** The log as a table: one group per day, one line per change. */

import { h } from "./dom.js";
import { clock, date } from "./format.js";
import { breakable, grouped } from "./parts.js";
import { ROLES } from "./session.js";
import { written } from "./setup.js";

const SENTENCES = {
  log_started: () => "The log starts here",
  signed_in: () => "Signed in",
  signed_out: () => "Signed out",
  sign_in_failed: ({ subject }) => (subject ? `Failed to sign in as ${subject}` : "Failed to sign in with a name that does not exist"),
  sign_in_blocked: ({ subject }) => (subject ? `Too many attempts to sign in as ${subject}. Blocked for a while` : "Too many attempts to sign in. Blocked for a while"),
  password_changed: () => "Changed their password",
  user_created: ({ subject, after }) => `Created ${subject} as ${ROLES[after]}`,
  role_changed: ({ subject, before, after }) => `Changed the role of ${subject} from ${ROLES[before]} to ${ROLES[after]}`,
  password_reset: ({ subject }) => `Gave ${subject} a new first password`,
  user_switched_off: ({ subject }) => `Switched ${subject} off`,
  user_switched_on: ({ subject }) => `Switched ${subject} on`,
  key_created: ({ subject, after }) => `Created the access key ${subject} as ${ROLES[after]}`,
  key_removed: ({ subject }) => `Removed the access key ${subject}`,
  code_tried: ({ subject }) => `Tried other code for ${subject}. Nothing was saved`,
};

/** A text for every entry, also for a kind this page does not know. */
export const sentence = (entry) => (SENTENCES[entry.action] ? SENTENCES[entry.action](entry) : `${entry.action} ${entry.subject ?? ""}`.trim());

const isMissing = (value) => value === null || value === undefined;

function setting({ subject: name, place: file, before, after }) {
  const change = isMissing(before) ? ["set to ", h("strong", null, written(after))] : isMissing(after) ? ["removed, was ", written(before)] : [written(before), " → ", h("strong", null, written(after))];
  return [h("div", null, h("span", { class: "setting" }, breakable(name)), h("span", { class: "value" }, change)), h("div", { class: "muted aside" }, file)];
}

/** Code: the changed lines, when it was changed here. What was edited by hand has no lines to show. */
function code({ place: file, before, after, detail, id }) {
  const what = isMissing(before) ? "Added" : isMissing(after) ? "Removed" : "Changed";
  const lines = (detail ?? "").split("\n").filter((line) => !/^(---|\+\+\+)/.test(line));
  const number = (sign) => lines.filter((line) => line.startsWith(sign)).length;
  return [
    h("div", null, `${what} `, h("span", { class: "setting" }, breakable(file))),
    detail &&
      h(
        "details",
        { id: `code-${id}` },
        h("summary", null, `${number("+")} lines added, ${number("-")} removed`),
        h("pre", { class: "difference", tabindex: "0", "aria-label": `Changes of ${file}` }, lines.map((line) => h("span", { class: { "+": "added", "-": "removed" }[line[0]] ?? "muted" }, `${line}\n`))),
      ),
  ];
}

const SHOWN = { setting_changed: setting, code_changed: code };

/** Entries of one day in a row. They come sorted by time. */
export function byDay(entries, now = Date.now() / 1000) {
  const days = [];
  for (const entry of entries) {
    const title = date(entry.at) === date(now) ? "Today" : date(entry.at);
    if (days.at(-1)?.title !== title) days.push({ title, rows: [] });
    days.at(-1).rows.push(entry);
  }
  return days;
}

export const logTable = (entries) =>
  grouped(
    "Log",
    [
      { name: "Time", style: "at", cell: ({ at }) => h("time", null, clock(at)) },
      { name: "Who", style: "who", cell: ({ actor, via }) => [actor, via && h("div", { class: "muted aside" }, `via ${via}`)] },
      { name: "What", cell: (entry) => [entry.reason && h("div", { class: "reason-given" }, entry.reason), SHOWN[entry.action]?.(entry) ?? sentence(entry)] },
      { name: "From", wide: true, cell: ({ address }) => address && h("span", { class: "mono muted" }, address) },
    ].filter(({ name }) => name !== "From" || entries.some(({ address }) => address)),
    byDay(entries),
    "settings log",
  );
