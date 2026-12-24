/** Who is signed in. The server decides what someone may do; the page only leaves out what would be refused. */

import { get } from "./api.js";
import { h } from "./dom.js";
import { address } from "./router.js";

/** Sent to the window after something was changed, so that the page is loaded again. */
export const CHANGED = "tapline:changed";
export const announceChange = () => dispatchEvent(new Event(CHANGED));

/** In this order each may do what the ones before it may. */
export const ROLES = { viewer: "Viewer", editor: "Editor", developer: "Developer", admin: "Administrator" };
export const MAY = {
  viewer: "Look at everything, and read who changed what",
  editor: "Change settings and try them",
  developer: "Write processors and add folders",
  admin: "Manage users and see who signed in",
};

export const session = () => get("session");

/** The user, or null when nobody is signed in or the server does not say. */
export const currentUser = async () => (await session()).data?.user ?? null;

export function includes(user, role) {
  const order = Object.keys(ROLES);
  return Boolean(user) && !user.must_change_password && order.indexOf(user.role) >= order.indexOf(role);
}

/** Signing in leads back to where the reader was. */
export const signInLink = (text, next = location.hash) => h("a", { class: "link", href: address("account", { next }) }, text);

/** What stands next to settings: edit them, sign in for that, or nothing. */
export function editLink(user, href) {
  if (user === undefined) return null;
  if (includes(user, "editor")) return h("a", { class: "button", href }, "Edit");
  return user === null || user.must_change_password ? h("a", { class: "button", href: address("account", { next: href }) }, "Sign in to edit") : null;
}

/** Why a page stays empty for this user. */
export function denied(user, role, what) {
  const allowed = Object.keys(ROLES).slice(Object.keys(ROLES).indexOf(role)).map((name) => ROLES[name]);
  return h("p", { class: "empty" }, user && !user.must_change_password ? `Your role is ${ROLES[user.role]}. To ${what} you need to be ${allowed.join(" or ")}.` : [signInLink("Sign in"), ` to ${what}.`]);
}
