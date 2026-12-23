/** Shows the page the address names, and keeps it current. */

import { failure, get } from "./api.js";
import { refreshTimes } from "./parts.js";
import { parse } from "./router.js";
import { setStreams } from "./streams.js";
import * as metrics from "./views/metrics.js";
import * as overview from "./views/overview.js";
import * as processors from "./views/processors.js";
import * as system from "./views/system.js";
import * as tasks from "./views/tasks.js";

/**
 * Each page has
 *   load(params)          -> { part: promise }; a slow part does not hold up the others
 *   render(parts, params) -> nodes; a part that is still loading is undefined
 *   title(params)         -> text
 */
const VIEWS = { overview, tasks, metrics, processors, system };
const REFRESH_MS = 30_000;
const PATIENCE_MS = 200;
const CHOOSING_MS = 60_000;
const SCROLLED = ".scroll, pre";

const main = document.getElementById("main");
const health = document.getElementById("health");
let visit = { page: null };
let choosingSince = null;

function open() {
  const { hash } = location;
  const { page, params } = parse(hash);
  visit = { page, params, parts: {}, drawn: null, isNewPage: visit.page !== null && visit.page !== page };
  for (const item of document.querySelectorAll(".pages a")) {
    if (parse(item.hash).page === page) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  document.title = `${VIEWS[page].title(params)} · Tapline`;
  load(visit);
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
  const nodes = VIEWS[target.page].render(target.parts, target.params).flat(Infinity).filter(Boolean);
  if (isFirst) for (const area of main.querySelectorAll(SCROLLED)) area.scrollTo(0, 0); // Other content starts at its top.
  if (isFirst && target.isNewPage) {
    main.replaceChildren(...nodes);
    main.querySelector("h1").focus({ preventScroll: true });
    scrollTo(0, 0);
  } else {
    replaceInPlace(nodes);
  }
}

/** Swaps the content but keeps the reader's place: focus, opened tables and scrolled areas. */
function replaceInPlace(nodes) {
  const focused = main.contains(document.activeElement) && document.activeElement !== main ? document.activeElement : null;
  const trail = focused && trailTo(focused);
  const opened = [...main.querySelectorAll("details[open]")].map((details) => details.id);
  const scrolled = [...main.querySelectorAll(SCROLLED)].map((area) => [area.scrollLeft, area.scrollTop]);

  main.replaceChildren(...nodes);

  for (const details of main.querySelectorAll("details")) details.open = opened.includes(details.id);
  main.querySelectorAll(SCROLLED).forEach((area, i) => scrolled[i] && area.scrollTo(...scrolled[i]));
  if (trail) restoreFocus(trail, visit);
}

/** Describes an element so that its successor can be found after the content was replaced. */
function trailTo(element) {
  const steps = [];
  for (let node = element; node !== main; node = node.parentElement) steps.unshift([...node.parentElement.children].indexOf(node));
  return { tag: element.tagName, id: element.id, href: element.getAttribute("href"), steps };
}

function successor({ tag, id, href, steps }) {
  if (id) return document.getElementById(id);
  if (href) return [...main.querySelectorAll("a")].find((link) => link.getAttribute("href") === href);
  const found = steps.reduce((node, step) => node?.children[step], main);
  return found?.tagName === tag ? found : null;
}

/** Charts are drawn a moment after they are inserted, so the successor may take a few frames to appear. */
function restoreFocus(trail, target, frames = 5) {
  if (target !== visit) return;
  const found = successor(trail);
  if (found) found.focus({ preventScroll: true });
  else if (frames > 0) requestAnimationFrame(() => restoreFocus(trail, target, frames - 1));
  else main.querySelector("h1")?.focus({ preventScroll: true });
}

async function showHealth() {
  const result = await get("status");
  const [state, text] = result.ok ? summarize(result.data.services) : ["unknown", failure(result, "The services are")];
  health.dataset.state = state;
  if (health.textContent !== text) health.textContent = text;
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
  showHealth();
  // Replacing an open list of options would close it under the reader's hand.
  const isChoosing = choosingSince !== null && Date.now() - choosingSince < CHOOSING_MS;
  if (!isChoosing) load(visit);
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

addEventListener("hashchange", open);
setInterval(refresh, REFRESH_MS);

get("pipeline/processors").then(({ data }) => {
  setStreams((data?.processors ?? []).map(({ name }) => name));
  open();
});
showHealth();
