/** Shows the page the address names, and keeps it current. */

import { failure, get, whenRefused } from "./api.js";
import { h } from "./dom.js";
import { count, plural, words } from "./format.js";
import { createInspector } from "./inspector.js";
import { listenToKeys } from "./keys.js";
import { refreshTimes } from "./parts.js";
import { withRange } from "./range.js";
import { address, parse } from "./router.js";
import { createSearch } from "./search.js";
import { CHANGED, ROLES, includes, session } from "./session.js";
import * as account from "./views/account.js";
import * as connections from "./views/connections.js";
import * as files from "./views/files.js";
import * as log from "./views/log.js";
import * as metrics from "./views/metrics.js";
import * as overview from "./views/overview.js";
import * as pipeline from "./views/pipeline.js";
import * as processors from "./views/processors.js";
import * as security from "./views/security.js";
import * as system from "./views/system.js";
import * as users from "./views/users.js";

/**
 * Each page has
 *   load(params)          -> { part: promise }; a slow part does not hold up the others
 *   render(parts, params) -> nodes; a part that is still loading is undefined
 *   title(params)         -> text
 *   local                 -> params that only change what is shown of the answers (optional)
 *   isOther(before, after) -> whether these params are about something else, which begins at its top (optional)
 *   first(parts)          -> the file that is open when the address names none (optional)
 */
const VIEWS = { overview, connections, files, metrics, processors, pipeline, log, users, security, system, account };
const REFRESH_MS = 30_000;
const PATIENCE_MS = 200;
const CHOOSING_MS = 60_000;
const SCROLLED = ".scroll, pre";

const main = document.getElementById("main");
const health = document.getElementById("health");
const sources = document.getElementById("sources");
const accountLink = document.getElementById("account");
const menu = document.getElementById("menu");
const inspector = createInspector(document.getElementById("inspector"), { close: () => openFile(null), step });
const search = createSearch(() => [...document.querySelectorAll(".pages a:not([hidden])")].filter((link) => !sources.contains(link) && link.textContent.trim()).map((link) => ({ name: link.textContent.trim(), href: link.getAttribute("href") })));
let visit = { page: null, params: {}, place: null };
let choosingSince = null;
let names = [];
/** The server shows nothing before the reader has signed in, or has chosen a password of their own. */
let mustSignIn = false;

function open() {
  if (mustSignIn && parse(location.hash).page !== "account") {
    history.replaceState(null, "", address("account", { next: location.hash })); // The sign-in leads back here.
  }
  const { page, params: named } = parse(location.hash);
  const params = withRange(named, page);
  const { file } = params;
  const held = ["file", ...(VIEWS[page].local ?? [])]; // What needs no other answers from the server.
  const rest = Object.fromEntries(Object.entries(params).filter(([key]) => !held.includes(key)));
  const place = JSON.stringify([page, rest]);
  inspector.show(page === "account" ? null : file);
  if (place === visit.place) {
    // Only another file or line: the page stays as it is and marks what is open.
    const isOther = VIEWS[page].isOther?.(visit.params, params);
    Object.assign(visit, { hash: location.hash, params, hasOpenedFirst: true });
    if (visit.drawn !== null && !main.querySelector("form")) redraw(visit); // What was typed must stay.
    if (isOther) {
      main.querySelector("nav.scroll [aria-current]")?.scrollIntoView({ block: "nearest" });
      scrollTo(0, 0);
    }
    return;
  }
  visit = { hash: location.hash, page, params, place, parts: {}, drawn: null, isNewPage: visit.page !== null && visit.page !== page };
  markPlace();
  document.title = `${VIEWS[page].title(params)} · Tapline`;
  load(visit);
}

/** Opens a file beside the page, or closes the one that is open. Going from file to file is one step back. */
function openFile(id) {
  const { page, params } = parse(location.hash);
  const hash = address(page, { ...params, file: id });
  if (params.file) history.replaceState(null, "", hash);
  else history.pushState(null, "", hash);
  open();
}

/** To the file before or after the open one, in the order they stand on the page. */
function step(by) {
  const links = [...main.querySelectorAll("[data-file]")];
  const at = links.findIndex((link) => link.dataset.file === visit.params.file);
  const next = links[at === -1 ? 0 : at + by];
  if (!next) return;
  openFile(next.dataset.file);
  const link = main.querySelector(`[data-file="${CSS.escape(next.dataset.file)}"]`);
  link?.scrollIntoView({ block: "nearest" });
  if (!document.getElementById("inspector").contains(document.activeElement)) link?.focus({ preventScroll: true });
}

/** Marks the page in the navigation, and the processor when the page is about one. */
function markPlace() {
  const mark = (item, isHere) => (isHere ? item.setAttribute("aria-current", "page") : item.removeAttribute("aria-current"));
  const source = visit.page === "processors" ? visit.params.processor : null;
  const pages = [...document.querySelectorAll(".pages a, .dock a")].filter((item) => !sources.contains(item) && !item.classList.contains("add"));
  for (const item of pages) mark(item, parse(item.hash).page === visit.page && !source);
  for (const item of sources.querySelectorAll("a")) mark(item, parse(item.hash).params.processor === source);
}

function load(target) {
  const parts = Object.entries(VIEWS[target.page].load(target.params));
  const patience = target.drawn === null && setTimeout(() => draw(target), PATIENCE_MS);
  let waiting = parts.length;
  for (const [name, promise] of parts) {
    promise.then((value) => {
      target.parts[name] = value;
      waiting -= 1;
      if (waiting === 0) clearTimeout(patience);
      if (waiting === 0 || target.drawn !== null) draw(target);
    });
  }
}

function draw(target) {
  if (target !== visit) return; // The reader has moved on.
  const data = JSON.stringify(target.parts);
  if (data === target.drawn) {
    refreshTimes(main);
    return;
  }
  const isFirst = target.drawn === null;
  target.drawn = data;
  const newest = !target.params.file && !target.hasOpenedFirst && VIEWS[target.page].first?.(target.parts);
  if (newest) {
    target.hasOpenedFirst = true; // Whoever closes it wants to see the page alone.
    history.replaceState(null, "", address(target.page, { ...parse(location.hash).params, file: newest }));
    Object.assign(target, { hash: location.hash, params: { ...target.params, file: newest } });
    inspector.show(newest);
  }
  redraw(target, isFirst);
}

function redraw(target, isFirst = false) {
  const trail = focusTrail(); // Before drawing, because a field that stays the same element is moved by it.
  const nodes = VIEWS[target.page].render(target.parts, target.params).flat(Infinity).filter(Boolean);
  if (isFirst && target.isNewPage) {
    main.replaceChildren(...nodes);
    main.querySelector("h1").focus({ preventScroll: true });
    scrollTo(0, 0);
  } else {
    replaceInPlace(nodes, isFirst, trail);
  }
  showChosen(target);
}

/** The chosen entry of a list may be far down in it. Shown once, then the reader scrolls. */
function showChosen(target) {
  const chosen = !target.hasShownChosen && main.querySelector(".files [aria-current]");
  if (!chosen) return;
  target.hasShownChosen = true;
  chosen.scrollIntoView({ block: "nearest" });
}

/**
 * Swaps the content but keeps the reader's place: focus, opened tables and scrolled areas.
 * For another address only the areas stay that say they have the same content. The others start at their top.
 */
function replaceInPlace(nodes, isOtherAddress, trail) {
  const opened = [...main.querySelectorAll("details[open]")].map((details) => details.id);
  const scrolled = [...main.querySelectorAll(SCROLLED)].map((area) => ({ content: area.dataset.content, place: [area.scrollLeft, area.scrollTop] }));

  main.replaceChildren(...nodes);

  for (const details of main.querySelectorAll("details")) details.open = opened.includes(details.id);
  main.querySelectorAll(SCROLLED).forEach((area, i) => {
    const before = scrolled[i];
    if (!before || (isOtherAddress && (!area.dataset.content || area.dataset.content !== before.content))) return;
    area.scrollTo(...before.place);
  });
  if (trail) restoreFocus(trail, visit);
}

const focusTrail = () => (main.contains(document.activeElement) && document.activeElement !== main ? trailTo(document.activeElement) : null);

/** Describes an element so that its successor can be found after the content was replaced. */
function trailTo(element) {
  const steps = [];
  for (let node = element; node !== main; node = node.parentElement) steps.unshift([...node.parentElement.children].indexOf(node));
  return { tag: element.tagName, id: element.id, href: element.getAttribute("href"), look: element.className, steps };
}

function successor({ tag, id, href, look, steps }) {
  if (id) return document.getElementById(id);
  if (href) {
    // Two links can lead to the same address, such as a chosen line and the chosen time range.
    const same = [...main.querySelectorAll("a")].filter((link) => link.getAttribute("href") === href);
    return same.find((link) => link.className === look) ?? same[0];
  }
  const found = steps.reduce((node, step) => node?.children[step], main);
  return found?.tagName === tag ? found : null;
}

const LATEST_MS = 2000;
let stopWaiting = () => {};

/** Charts are drawn some time after they are inserted, so the successor may appear later. The page may be drawn again before. */
function restoreFocus(trail, target) {
  stopWaiting();
  const isNeeded = () => target === visit && [document.body, main, null].includes(document.activeElement);
  const attempt = () => {
    const found = isNeeded() ? successor(trail) : null;
    found?.focus({ preventScroll: true });
    if (found || !isNeeded()) stopWaiting();
  };
  const observer = new MutationObserver(attempt);
  const timer = setTimeout(() => {
    stopWaiting();
    if (isNeeded()) main.querySelector("h1")?.focus({ preventScroll: true });
  }, LATEST_MS);
  stopWaiting = () => {
    observer.disconnect();
    clearTimeout(timer);
  };
  observer.observe(main, { childList: true, subtree: true });
  attempt();
}

async function showHealth() {
  const result = await get("status");
  const [state, text] = result.ok ? summarize(result.data.services) : ["unknown", failure(result, "The services are")];
  health.dataset.state = state;
  if (health.textContent !== text) health.textContent = text;
}

let turns = 0;
let newest = null;

function showUser() {
  turns += 1;
  newest = askWho(turns);
  return newest;
}

async function askWho(turn) {
  const { data } = await session();
  if (turn !== turns) return newest; // Someone may have signed in since. Whoever waits gets the newest answer.
  const user = data?.user ?? null;
  if (data) mustSignIn = data.needs_sign_in && (!user || user.must_change_password);
  accountLink.replaceChildren(...(user ? [h("span", null, user.name), h("span", { class: "muted" }, ROLES[user.role])] : ["Sign in"]));
  accountLink.title = user ? "Your account" : "";
  for (const item of document.querySelectorAll("[data-for]")) item.hidden = !includes(user, item.dataset.for);
  // What was typed into a form must stay, also when the session has ended. Saving says so.
  const isTyping = visit.drawn !== null && main.querySelector("form");
  if (mustSignIn && visit.page !== null && visit.page !== "account" && !isTyping) open();
  return undefined;
}

/** What stands around every page. */
function showSurroundings() {
  if (mustSignIn) return;
  showHealth();
  loadProcessors();
}

function summarize(services) {
  const down = services.filter(({ state }) => state === "down");
  const unknown = services.filter(({ state }) => state === "unknown");
  if (down.length === 1) return ["down", `${down[0].name} is down`];
  if (down.length) return ["down", `${down.length} services are down`];
  if (unknown.length) return ["unknown", `${unknown[0].name}: state unknown`];
  return ["up", "All services up"];
}

function refresh() {
  if (document.visibilityState !== "visible") return;
  showUser().then(showSurroundings);
  // Replacing an open list of options would close it under the reader's hand.
  const isChoosing = choosingSince !== null && Date.now() - choosingSince < CHOOSING_MS;
  // What was typed into a form must stay.
  if (!isChoosing && !main.querySelector("form")) load(visit);
  inspector.refresh();
}

/** The processors in the navigation, in the configured order, with how many of their stations need somebody now. */
async function loadProcessors() {
  const { ok, data } = await get("pipeline/names");
  if (!ok) return;
  if (data.names.join() !== names.join()) {
    names = data.names;
    sources.replaceChildren(
      ...names.map((name) => h("a", { href: address("processors", { processor: name }), title: name }, h("span", null, words(name)), h("span", { class: "failures" }))),
    );
    markPlace();
  }
  const { stations = [] } = (await get("stations", { range: "1h" })).data ?? {};
  for (const item of sources.children) {
    const wrong = stations.filter(({ processor, state }) => processor === item.title && ["failing", "silent", "unreachable"].includes(state)).length;
    item.lastChild.textContent = wrong ? count(wrong) : "";
    item.lastChild.title = wrong ? `${plural(wrong, "station")} with a problem` : "";
  }
}

const startChoosing = ({ target }) => target.matches("select") && (choosingSince = Date.now());
const stopChoosing = () => (choosingSince = null);
main.addEventListener("pointerdown", startChoosing);
main.addEventListener("keydown", startChoosing);
main.addEventListener("change", stopChoosing);
main.addEventListener("focusout", stopChoosing);

document.getElementById("skip").addEventListener("click", (event) => {
  event.preventDefault(); // The address belongs to the pages.
  main.focus();
});

/** On a phone the navigation is behind a button. */
const showMenu = (isOpen) => menu.setAttribute("aria-expanded", String(isOpen));
menu.addEventListener("click", () => showMenu(menu.getAttribute("aria-expanded") !== "true"));
for (const id of ["search", "find"]) {
  document.getElementById(id).addEventListener("click", () => {
    showMenu(false);
    search();
  });
}

listenToKeys({
  search,
  step: (by) => (visit.params.file || visit.page === "files") && (step(by), true),
  leave: () => {
    if (menu.getAttribute("aria-expanded") === "true") showMenu(false);
    else if (visit.params.file) openFile(null);
  },
});

/** A click from file to file replaces the address too, so that "back" leads to the page and not through all of them. */
main.addEventListener("click", (event) => {
  const link = event.target.closest?.("[data-file]");
  const isPlain = event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
  if (!link || !isPlain || parse(link.hash).page !== visit.page) return;
  event.preventDefault();
  openFile(link.dataset.file);
});

addEventListener("hashchange", async () => {
  showMenu(false);
  if (mustSignIn) await showUser(); // They may have done it just now.
  open();
});
addEventListener(CHANGED, () => {
  showUser().then(showSurroundings);
  if (location.hash !== visit.hash) return; // The reader is on the way to another page, which loads itself.
  visit.drawn = ""; // Draw again even when the answers are the same.
  load(visit);
});
setInterval(refresh, REFRESH_MS);

let asking = null;
whenRefused(() => (asking ??= showUser().finally(() => (asking = null)))); // Many parts of a page are refused at once.

await showUser(); // First, so that a stranger sees the sign-in and not a page full of refusals.
open();
showSurroundings();
