/** Who may do what. For administrators, as a part of the setup page. */

import { failure, refusal, send } from "../api.js";
import { h } from "../dom.js";
import { moment } from "../format.js";
import { choose, field, form } from "../forms.js";
import { block, loading, notice, table } from "../parts.js";
import { ROLES, announceChange } from "../session.js";

const OPTIONS = Object.entries(ROLES);

/** The first password of someone, until the administrator has passed it on. It cannot be shown again. */
let issued = null;
let problem = null;
addEventListener("hashchange", () => (issued = problem = null));

/** Does one thing for a user, and draws the page again with the result. */
async function act(method, path, body, ondone) {
  const answer = await send(method, path, body);
  problem = answer.ok ? null : refusal(answer);
  if (answer.ok) ondone?.(answer.data);
  announceChange();
}

export function users(result, me) {
  if (!result) return loading();
  if (!result.ok) return notice(failure(result, "The users are"));
  return [issued && passOn(issued), problem && h("p", { class: "notice danger", role: "alert" }, problem), block("Users", userTable(result.data.users, me)), block("Add a user", add()), block("Roles", roles())];
}

const passOn = ({ name, password }) =>
  h(
    "section",
    { class: "block", role: "status", "aria-label": "First password" },
    h("h2", null, `First password of ${name}`),
    h("code", { class: "command narrow" }, password),
    h("p", { class: "muted aside" }, "Pass it on now. It is not stored and cannot be shown again. It has to be changed when signing in."),
    h("button", { class: "button spaced", type: "button", onclick: () => ((issued = null), announceChange()) }, "Done"),
  );

const userTable = (rows, me) =>
  table(
    "Users",
    [
      { name: "Name", cell: ({ name }) => h("span", { class: "person" }, name, name === me.name && h("span", { class: "muted" }, " (you)")) },
      {
        name: "Role",
        cell: ({ name, role }) =>
          choose({ "aria-label": `Role of ${name}`, onchange: ({ target }) => act("PATCH", `users/${encodeURIComponent(name)}`, { role: target.value }) }, OPTIONS, role),
      },
      { name: "State", wide: true, cell: ({ is_active: isActive, must_change_password: isNew }) => (!isActive ? "Switched off" : isNew ? "Has a first password" : "Active") },
      { name: "Last signed in", wide: true, cell: ({ signed_in_at: at }) => (at ? h("time", { class: "exact" }, moment(at)) : "Never") },
      {
        name: "",
        num: true,
        cell: ({ name, is_active: isActive }) => {
          const path = `users/${encodeURIComponent(name)}`;
          return h(
            "span",
            { class: "row-actions" },
            isActive && h("button", { class: "button", type: "button", "aria-label": `New password for ${name}`, onclick: () => confirm(`Give ${name} a new password? The old one stops working and all sessions end.`) && act("POST", `${path}/password`, {}, ({ password }) => (issued = { name, password })) }, "New password"),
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
      label: "Add a user",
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

const roles = () =>
  h(
    "dl",
    { class: "stack" },
    [
      ["Everybody", "Can look at the dashboard, without signing in."],
      ["Viewer", "Can also read who changed which setting."],
      ["Editor", "Can also change settings."],
      ["Administrator", "Can also manage users and read who signed in."],
    ].map(([name, text]) => h("div", null, h("dt", null, name), h("dd", { class: "muted" }, text))),
  );
