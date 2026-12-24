/** The page before the dashboard: signing in, the first password, and the first user. */

import { h, svg } from "./dom.js";

const LINES = 6;

/** The logo, continued: what comes in from one corner leaves towards the other one, turned. */
function art() {
  const arcs = Array.from({ length: LINES }, (_, i) => 6 + i * 7.85);
  return svg(
    "svg",
    { viewBox: "0 0 64 64", preserveAspectRatio: "xMidYMid slice", "aria-hidden": "true" },
    arcs.map((r) => svg("path", { d: `M0 ${r}A${r} ${r} 0 0 0 ${r} 0M64 ${64 - r}A${r} ${r} 0 0 0 ${64 - r} 64` })),
  );
}

const brand = () => {
  const link = h("a", { class: "brand", href: "#/overview", "aria-label": "Tapline, overview" });
  link.append(...[...document.querySelector(".side .brand").children].map((child) => child.cloneNode(true)));
  return link;
};

export const entry = (title, lead, ...content) =>
  h(
    "div",
    { class: "entry" },
    h("div", { class: "entry-side" }, brand(), h("div", { class: "entry-body" }, h("h1", { tabindex: "-1" }, title), h("p", { class: "muted" }, lead), content)),
    h("div", { class: "entry-art" }, art()),
  );
