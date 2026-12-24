/** Sign in, one's own account, and access for Claude. */

import { failure, get, send } from "../api.js";
import { h } from "../dom.js";
import { entry } from "../entry.js";
import { choose, field, form } from "../forms.js";
import { date, moment } from "../format.js";
import { copyable, heading, loading, notice, part, table } from "../parts.js";
import { address, parse } from "../router.js";
import { MAY, ROLES, announceChange, session } from "../session.js";

const DAYS = [["30", "30 days"], ["90", "90 days"], ["365", "1 year"]];

/** A new access key, until the reader leaves the page. It cannot be shown again. */
let issued = null;
addEventListener("hashchange", () => (issued = null));

export const title = () => "Account";

export function load() {
  const current = session();
  const isReady = ({ data }) => data?.user && !data.user.must_change_password;
  return { session: current, keys: current.then((answer) => (isReady(answer) ? get("keys") : null)) };
}

/** Only a page of the dashboard can follow, whatever the address says. */
function goOn({ next }) {
  const { page, params } = parse(next ?? "");
  location.hash = next ? address(page, params) : address("overview");
  announceChange();
}

export function render({ session: answer, keys }, params) {
  // Both answers first: drawing a form a second time would empty it under the hands of the reader.
  const isReady = answer?.data?.user && !answer.data.user.must_change_password;
  if (!answer || keys === undefined || (isReady && !keys)) return [heading("Account"), loading()];
  if (!answer.ok) return [heading("Sign in"), notice(failure(answer, "Whether you are signed in is"))];
  const { user, has_users: hasUsers, needs_sign_in: isClosed, code_enabled: hasCode } = answer.data;
  if (!user) return [hasUsers ? signIn(params, isClosed) : first(isClosed)];
  if (user.must_change_password) {
    return [entry("Choose a password", `Welcome, ${user.name}. The password you were given is for this one time. Choose one that nobody else knows.`, newPassword(params))];
  }
  return [heading("Account"), about(user), claude(user, keys, hasCode), part("Password", h("p", null, "All your other sessions end when you change it. Access keys stay."), newPassword({ next: address("account") }))];
}

const first = (isClosed) =>
  entry(
    "Create the first administrator",
    "There are no users yet. Run this on the machine of the dashboard. It prints a first password, with which you sign in here.",
    copyable("pixi run user add ada --role admin"),
    !isClosed && lookAround(),
  );

const lookAround = () => h("p", { class: "entry-more" }, h("a", { class: "link", href: address("overview") }, "Look around without signing in"));

/** A password with a button to see it, for a phone and for long ones. */
function password(id, autocomplete) {
  const input = h("input", { id, type: "password", autocomplete, maxlength: 200, required: true });
  const button = h(
    "button",
    {
      class: "reveal",
      type: "button",
      "aria-pressed": "false",
      "aria-controls": id,
      onclick: () => {
        const isShown = input.type === "password";
        input.type = isShown ? "text" : "password";
        button.setAttribute("aria-pressed", String(isShown));
        button.textContent = isShown ? "Hide" : "Show";
      },
    },
    "Show",
  );
  return { input, box: h("div", { class: "with-button" }, input, button) };
}

function signIn(params, isClosed) {
  const name = h("input", { id: "name", autocomplete: "username", autocapitalize: "none", spellcheck: "false", maxlength: 60 });
  const secret = password("password", "current-password");
  const { element } = form(
    {
      label: "Sign in",
      action: "Sign in",
      onsend: () => send("POST", "session", { name: name.value, password: secret.input.value }),
      ondone: ({ user }) => (user.must_change_password ? announceChange() : goOn(params)),
      onrefused: () => {
        secret.input.value = "";
        secret.input.focus();
      },
    },
    field("Name", name),
    field("Password", secret.input, "Forgotten? An administrator can give you a new one.", secret.box),
  );
  const why = isClosed ? "The results and settings here are only for those who have a user." : "To change settings, write processors and see who changed what.";
  return entry("Sign in", why, element, !isClosed && lookAround());
}

function about({ name, role }) {
  const order = Object.keys(ROLES);
  return part(
    "You",
    h("p", null, "What your role lets you do. An administrator can change it."),
    h(
      "div",
      { class: "line-up" },
      h("p", null, h("strong", null, name), " ", h("span", { class: "muted" }, ROLES[role])),
      h("button", { class: "button", type: "button", onclick: async () => (await send("DELETE", "session")) && announceChange() }, "Sign out"),
    ),
    h("ul", { class: "may" }, order.slice(0, order.indexOf(role) + 1).map((one) => h("li", null, MAY[one]))),
  );
}

function newPassword(params) {
  const [current, next, again] = [password("current", "current-password"), password("new", "new-password"), password("again", "new-password")];
  const { element } = form(
    {
      label: "New password",
      action: "Save the password",
      onsend: async () =>
        next.input.value === again.input.value
          ? send("POST", "session/password", { current: current.input.value, new: next.input.value })
          : { ok: false, status: 400, data: { error: "The new password was typed in two different ways" } },
      ondone: () => goOn(params),
    },
    field("Current password", current.input, null, current.box),
    field("New password", next.input, "At least 12 characters. A sentence is easy to remember.", next.box),
    field("New password again", again.input, null, again.box),
  );
  return element;
}

function claude(user, keys, hasCode) {
  const canWrite = Object.keys(ROLES).indexOf(user.role) >= Object.keys(ROLES).indexOf("developer");
  return part(
    "Connect Claude",
    [
      h("p", null, "With an access key, Claude can look at the pipeline, try settings, and change them and processors for you, as far as the key allows."),
      h("p", null, "What Claude does is in the log under your name."),
      canWrite && !hasCode && h("p", null, "Writing code is switched off on this server. ", h("code", null, "DASHBOARD_ALLOW_CODE=true"), " switches it on."),
    ],
    issued ? connect(issued) : newKey(user),
    keys.ok ? keys.data.keys.length > 0 && keyTable(keys.data.keys) : notice(failure(keys, "Your access keys are")),
  );
}

function newKey(user) {
  const order = Object.keys(ROLES);
  const name = h("input", { id: "key-name", value: "Claude", maxlength: 40, autocomplete: "off" });
  const role = choose({ id: "key-role" }, order.slice(0, order.indexOf(user.role) + 1).map((one) => [one, `${ROLES[one]}: ${MAY[one].toLowerCase()}`]), "viewer");
  const days = choose({ id: "key-days" }, DAYS, "90");
  return form(
    {
      label: "New access key",
      action: "Create a key",
      onsend: () => send("POST", "keys", { name: name.value, role: role.value, days: Number(days.value) }),
      ondone: ({ key }) => {
        issued = key;
        announceChange();
      },
    },
    field("Name", name, "To recognise it in the log, such as Claude on my laptop."),
    field("What it may do", role),
    field("Valid for", days),
  ).element;
}

const connect = (key) =>
  h(
    "div",
    { class: "issued", role: "status", "aria-label": "New access key" },
    h("h3", null, "Your key"),
    h("p", { class: "muted" }, "Run this where you use Claude. The key is shown only now. Whoever has it can do what it allows."),
    copyable(`claude mcp add --transport http tapline ${location.origin}/mcp \\\n  --header "Authorization: Bearer ${key}"`),
    h("p", { class: "muted" }, "Then ask, for example: ", h("q", null, "Which processor fails most, and would another setting help?")),
    h("button", { class: "button", type: "button", onclick: () => ((issued = null), announceChange()) }, "Done"),
  );

const keyTable = (keys) =>
  table(
    "Access keys",
    [
      { name: "Key", cell: ({ name }) => name },
      { name: "May do", cell: ({ role }) => ROLES[role] },
      { name: "Last used", wide: true, cell: ({ used_at: at }) => (at ? h("time", { class: "exact" }, moment(at)) : "Never") },
      { name: "Valid until", wide: true, cell: ({ ends_at: at }) => (at * 1000 < Date.now() ? "Ended" : date(at)) },
      { name: "", num: true, cell: ({ id, name }) => h("button", { class: "button", type: "button", "aria-label": `Remove ${name}`, onclick: async () => (await send("DELETE", `keys/${id}`)) && announceChange() }, "Remove") },
    ],
    keys,
  );
