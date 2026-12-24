/** Who may do what? For administrators. */

import { failure, get, refusal, send } from "../api.js";
import { h } from "../dom.js";
import { choose, field, form } from "../forms.js";
import { moment } from "../format.js";
import { copyable, heading, loading, notice, part, table } from "../parts.js";
import { MAY, ROLES, announceChange, denied, includes, session } from "../session.js";

const OPTIONS = Object.entries(ROLES);

/** The first password of someone, until the administrator has passed it on. It cannot be shown again. */
let issued = null;
let problem = null;
addEventListener("hashchange", () => (issued = problem = null));

export const title = () => "Users";

export function load() {
  const current = session();
  const user = current.then(({ data }) => data?.user ?? null);
  const isClosed = current.then(({ data }) => data?.needs_sign_in ?? null);
  return { user, isClosed, users: user.then((found) => (includes(found, "admin") ? get("users") : null)) };
}

export function render({ user, isClosed, users: result }) {
  const head = heading("Users");
  if (user === undefined) return [head, loading()];
  if (!includes(user, "admin")) return [head, denied(user, "admin", "manage users")];
  if (!result) return [head, loading()];
  if (!result.ok) return [head, notice(failure(result, "The users are"))];
  return [
    head,
    issued && passOn(issued),
    problem && h("p", { class: "notice danger", role: "alert" }, problem),
    part("People", h("p", null, "A role counts at once. Nobody is deleted, because the log names them. Switch them off instead."), userTable(result.data.users, user)),
    part("Add someone", h("p", null, "They get a first password from you, and choose their own when they sign in."), add()),
    part("Roles", h("p", null, isClosed ? "Only who is signed in can look at the dashboard." : "Everybody can look at the dashboard, also without signing in."), roles()),
  ];
}

/** Does one thing for a user, and draws the page again with the result. */
async function act(method, path, body, ondone) {
  const answer = await send(method, path, body);
  problem = answer.ok ? null : refusal(answer);
  if (answer.ok) ondone?.(answer.data);
  announceChange();
}

const passOn = ({ name, password }) =>
  h(
    "section",
    { class: "block issued", role: "status", "aria-label": "First password" },
    h("h2", null, `First password of ${name}`),
    copyable(password),
    h("p", { class: "muted aside" }, "Pass it on now. It is not stored and cannot be shown again."),
    h("button", { class: "button", type: "button", onclick: () => ((issued = null), announceChange()) }, "Done"),
  );

const userTable = (rows, me) =>
  table(
    "Users",
    [
      { name: "Name", cell: ({ name, is_active: isActive, must_change_password: isNew }) => h("span", { class: "person" }, name, h("div", { class: "muted aside" }, name === me.name ? "You" : !isActive ? "Switched off" : isNew ? "Has a first password" : "")) },
      {
        name: "Role",
        cell: ({ name, role }) =>
          choose({ "aria-label": `Role of ${name}`, onchange: ({ target }) => act("PATCH", `users/${encodeURIComponent(name)}`, { role: target.value }) }, OPTIONS, role),
      },
      { name: "Last signed in", wide: true, cell: ({ signed_in_at: at }) => (at ? h("time", { class: "exact" }, moment(at)) : "Never") },
      {
        name: "",
        num: true,
        cell: ({ name, is_active: isActive }) => {
          const path = `users/${encodeURIComponent(name)}`;
          return h(
            "span",
            { class: "row-actions" },
            isActive && h("button", { class: "button", type: "button", "aria-label": `New password for ${name}`, onclick: () => confirm(`Give ${name} a new password? The old one stops working, and all sessions and access keys end.`) && act("POST", `${path}/password`, {}, ({ password }) => (issued = { name, password })) }, "New password"),
            h("button", { class: "button", type: "button", "aria-label": `Switch ${name} ${isActive ? "off" : "on"}`, onclick: () => act("PATCH", path, { is_active: !isActive }) }, isActive ? "Switch off" : "Switch on"),
          );
        },
      },
    ],
    rows,
  );

function add() {
  const name = h("input", { id: "new-user", autocomplete: "off", autocapitalize: "none", spellcheck: "false", maxlength: 60 });
  const role = choose({ id: "new-role" }, OPTIONS, "viewer");
  return form(
    {
      label: "Add someone",
      action: "Add",
      onsend: () => send("POST", "users", { name: name.value, role: role.value }),
      ondone: ({ password }) => {
        issued = { name: name.value.trim(), password };
        problem = null;
        announceChange();
        scrollTo(0, 0);
      },
    },
    field("Name", name, "Letters, digits and . _ @ + -"),
    field("Role", role),
  ).element;
}

/** Who may do what, one line per right. */
const roles = () =>
  table(
    "Roles",
    [
      { name: "May", cell: ([, text]) => text },
      ...OPTIONS.map(([role, name], i) => ({
        name,
        style: "tick",
        cell: ([needed]) => (Object.keys(ROLES).indexOf(needed) <= i ? h("span", { role: "img", "aria-label": "Yes" }, "✓") : h("span", { class: "muted", role: "img", "aria-label": "No" }, "–")),
      })),
    ],
    Object.entries(MAY),
  );
