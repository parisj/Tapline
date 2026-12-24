/** The log: who changed what, when and why. */

import { h } from "./dom.js";
import { moment } from "./format.js";
import { breakable, table } from "./parts.js";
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
};

/** A text for every entry, also for a kind this page does not know. */
export const sentence = (entry) => (SENTENCES[entry.action] ? SENTENCES[entry.action](entry) : `${entry.action} ${entry.subject ?? ""}`.trim());

const isMissing = (value) => value === null || value === undefined;

function setting({ subject: name, place: file, before, after }) {
  const change = isMissing(before) ? ["set to ", h("strong", null, written(after))] : isMissing(after) ? ["removed, was ", written(before)] : [written(before), " → ", h("strong", null, written(after))];
  return [h("div", null, h("span", { class: "setting" }, breakable(name)), "  ", h("span", { class: "value" }, change)), h("div", { class: "muted aside" }, file)];
}

export const logTable = (entries) =>
  table(
    "Log",
    [
      { name: "When", style: "at", cell: ({ at }) => h("time", { class: "exact" }, moment(at)) },
      { name: "Who", cell: ({ actor }) => actor },
      { name: "What", cell: (entry) => [entry.action === "setting_changed" ? setting(entry) : sentence(entry), entry.reason && h("div", { class: "reason-given" }, entry.reason)] },
      { name: "From", wide: true, cell: ({ address }) => address && h("span", { class: "mono muted" }, address) },
    ].filter(({ name }) => name !== "From" || entries.some(({ address }) => address)),
    entries,
    "settings log",
  );
