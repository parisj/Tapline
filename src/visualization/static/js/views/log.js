/** Who changed what, when and why? */

import { failure, get } from "../api.js";
import { h } from "../dom.js";
import { logTable } from "../log.js";
import { block, choice, empty, heading, loading, notice } from "../parts.js";
import { address } from "../router.js";
import { currentUser, denied, includes } from "../session.js";

const KINDS = [["settings", "Settings and code"], ["users", "Users and sign-ins"]];

export const title = () => "Log";

export function load({ kind = "settings", before }) {
  const user = currentUser();
  // Without a user there would be nothing but a refusal.
  return { user, log: user.then((found) => (includes(found, "viewer") ? get("log", { kind, before }) : null)) };
}

export function render({ user, log: result }, { kind = "settings", before }) {
  const link = (value, id) => address("log", { kind: value === "settings" ? null : value, before: id });
  const head = heading("Log", includes(user, "admin") && choice("Kind of entries", KINDS, kind, (value) => link(value)));
  if (user === undefined) return [head, loading()];
  if (!includes(user, "viewer")) return [head, denied(user, "viewer", "read who changed what")];
  if (!result) return [head, loading()];
  if (!result.ok) return [head, notice(failure(result, "The log is"))];
  const { entries, more } = result.data;
  if (!entries.length) return [head, empty("Nothing was changed yet.")];
  const page = (text, id) => h("a", { class: "button", href: link(kind, id) }, text);
  return [head, block(null, logTable(entries), (more || before) && h("p", { class: "actions" }, before && page("Newest"), more && page("Older", entries.at(-1).id)))];
}
