/** Who is signed in. The server decides what someone may do; the page only leaves out what would be refused. */

import { get } from "./api.js";
import { h } from "./dom.js";
import { address } from "./router.js";

/** Sent to the window after something was changed, so that the page is loaded again. */
export const CHANGED = "tapline:changed";
export const announceChange = () => dispatchEvent(new Event(CHANGED));

export const ROLES = { viewer: "Viewer", editor: "Editor", admin: "Administrator" };

/** The user, or null when nobody is signed in or the server does not say. */
export const currentUser = async () => (await get("session")).data?.user ?? null;

const isReady = (user) => Boolean(user) && !user.must_change_password;
export const mayEdit = (user) => isReady(user) && user.role !== "viewer";
export const mayManage = (user) => isReady(user) && user.role === "admin";
export const mayReadLog = isReady;

/** Signing in leads back to where the reader was. */
export const signInLink = (text, next = location.hash) => h("a", { class: "link", href: address("account", { next }) }, text);

/** What stands next to the title of settings: edit them, sign in for that, or nothing. */
export function editLink(user, href) {
  if (user === undefined) return null;
  if (mayEdit(user)) return h("a", { class: "button", href }, "Edit");
  return user === null || user.must_change_password ? h("a", { class: "button", href: address("account", { next: href }) }, "Sign in to edit") : null;
}

export const needsEditor = (user) =>
  h("p", { class: "empty" }, user && !user.must_change_password ? `Your role is ${ROLES[user.role]}. Only editors and administrators can change settings.` : [signInLink("Sign in"), " to change settings."]);
