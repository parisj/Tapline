/** Shows the page the address names, and keeps it current. */

import { get } from "./api.js";
import { h } from "./dom.js";
import { parse } from "./router.js";
import * as metrics from "./views/metrics.js";
import * as overview from "./views/overview.js";
import * as processors from "./views/processors.js";
import * as system from "./views/system.js";
import * as tasks from "./views/tasks.js";

/** Each page has load(params) -> data, render(data, params) -> nodes and title(params) -> text. */
const VIEWS = { overview, tasks, metrics, processors, system };
const REFRESH_MS = 30_000;
const LOADING_AFTER_MS = 200;

const main = document.getElementById("main");
const health = document.getElementById("health");
let shown = { hash: null, page: null, data: null };

async function show() {
  const { hash } = location;
  const { page, params } = parse(hash);
  const view = VIEWS[page];
  const moved = hash !== shown.hash;
  const slow = moved && setTimeout(() => main.replaceChildren(h("p", { class: "muted" }, "Loading")), LOADING_AFTER_MS);

  const result = await view.load(params);
  clearTimeout(slow);
  if (hash !== location.hash) return; // The reader has moved on.

  const data = JSON.stringify(result);
  if (!moved && data === shown.data) return;
  replaceContent(view.render(result, params), page !== shown.page && shown.page !== null);
  document.title = `${view.title(params)} · Tapline`;
  for (const item of document.querySelectorAll(".pages a")) {
    if (parse(item.hash).page === page) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  shown = { hash, page, data };
}

/** Swaps the content but keeps what the reader was doing: focus and opened tables. */
function replaceContent(nodes, isNewPage) {
  const active = main.contains(document.activeElement) ? document.activeElement : null;
  const focused = active && { id: active.id, href: active.getAttribute("href") };
  const opened = [...main.querySelectorAll("details[open]")].map((details) => details.id);

  main.replaceChildren(...nodes.flat(Infinity).filter(Boolean));

  for (const details of main.querySelectorAll("details")) details.open = opened.includes(details.id);
  if (isNewPage) {
    main.querySelector("h1")?.focus({ preventScroll: true });
    scrollTo(0, 0);
  } else if (focused) {
    const same = (element) => (focused.id ? element.id === focused.id : focused.href && element.getAttribute("href") === focused.href);
    const target = [...main.querySelectorAll("a, select, input")].find(same) ?? main.querySelector("h1");
    target?.focus({ preventScroll: true });
  }
}

async function showHealth() {
  const { ok, data } = await get("status");
  const services = ok ? data.services : [];
  const down = services.filter(({ state }) => state === "down");
  const unknown = services.filter(({ state }) => state === "unknown");
  const [state, text] = !ok
    ? ["down", "Dashboard server does not answer"]
    : down.length === 1
      ? ["down", `${down[0].name} is down`]
      : down.length
        ? ["down", `${down.length} services are down`]
        : unknown.length
          ? ["unknown", `${unknown[0].name}: state unknown`]
          : ["up", "All services up"];
  health.dataset.state = state;
  if (health.textContent !== text) health.textContent = text;
}

addEventListener("hashchange", show);
setInterval(() => {
  if (document.visibilityState !== "visible") return;
  const editing = document.activeElement?.matches("select, input");
  if (!editing) show();
  showHealth();
}, REFRESH_MS);
show();
showHealth();
