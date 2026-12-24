/** Sign in, and one's own account. */

import { get, send } from "../api.js";
import { h } from "../dom.js";
import { field, form } from "../forms.js";
import { block, heading, loading, notice } from "../parts.js";
import { address, parse } from "../router.js";
import { ROLES, announceChange } from "../session.js";

export const title = () => "Account";

export const load = () => ({ session: get("session") });

const password = (autocomplete) => h("input", { type: "password", autocomplete, maxlength: 200, required: true });

/** Only a page of the dashboard can follow, whatever the address says. */
function goOn({ next }) {
  const { page, params } = parse(next ?? "");
  location.hash = next ? address(page, params) : address("account");
  announceChange();
}

export function render({ session }, params) {
  if (!session) return [heading("Account"), loading()];
  if (!session.ok) return [heading("Sign in"), notice("Signing in is not possible at the moment: the dashboard server does not answer as expected.")];
  const { user, has_users: hasUsers } = session.data;
  if (!user) return [heading("Sign in"), hasUsers ? signIn(params) : first()];
  if (user.must_change_password) return [heading("Choose a password"), block(null, h("p", null, `Welcome, ${user.name}. The password you were given works only once. Choose one that nobody else knows.`), newPassword(params))];
  return [heading("Account"), about(user), block("Change the password", newPassword(params))];
}

const first = () =>
  block(
    "There are no users yet",
    h("p", null, "Create the first administrator on the machine the dashboard runs on. The command prints a first password."),
    h("code", { class: "command narrow" }, "pixi run user add ada --role admin"),
  );

function signIn(params) {
  const name = h("input", { id: "name", autocomplete: "username", autocapitalize: "none", spellcheck: "false", maxlength: 60 });
  const secret = password("current-password");
  const { element } = form(
    {
      label: "Sign in",
      action: "Sign in",
      onsend: () => send("POST", "session", { name: name.value, password: secret.value }),
      ondone: ({ user }) => (user.must_change_password ? announceChange() : goOn(params)),
      onrefused: () => {
        secret.value = "";
        secret.focus();
      },
    },
    field("Name", name),
    field("Password", secret),
  );
  return block(null, h("p", { class: "muted" }, "Everybody can look at the dashboard. Changing something needs a user."), element);
}

const about = ({ name, role }) =>
  h(
    "section",
    { class: "block line-up", "aria-label": "User" },
    h("p", null, name, " ", h("span", { class: "muted" }, ROLES[role])),
    h("button", { class: "button", type: "button", onclick: async () => (await send("DELETE", "session")) && announceChange() }, "Sign out"),
  );

function newPassword(params) {
  const current = password("current-password");
  const next = password("new-password");
  const again = password("new-password");
  const { element } = form(
    {
      label: "Password",
      action: "Save the password",
      onsend: async () =>
        next.value === again.value
          ? send("POST", "session/password", { current: current.value, new: next.value })
          : { ok: false, status: 400, data: { error: "The new password was typed in two different ways" } },
      ondone: () => goOn(params),
    },
    field("Current password", current),
    field("New password", next, "At least 12 characters. All your other sessions end."),
    field("New password again", again),
  );
  return element;
}
