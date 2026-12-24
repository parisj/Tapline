/** Categories with their shares, the most frequent one first. */

import { h } from "./dom.js";
import { count, percent, words } from "./format.js";

/** The first `most` categories by name, and the others as one: [[name, how many], ...] */
export function ranked(categories, most) {
  const sorted = Object.entries(categories).sort((a, b) => b[1] - a[1]);
  const rest = sorted.slice(most);
  return [...sorted.slice(0, most), ...(rest.length ? [[`${rest.length} others`, rest.reduce((sum, [, n]) => sum + n, 0)]] : [])];
}

export const total = (categories) => Object.values(categories).reduce((sum, n) => sum + n, 0);

export function shares(categories, most = 7) {
  const all = total(categories);
  return h(
    "dl",
    { class: "shares" },
    ranked(categories, most).map(([name, n]) =>
      h("div", null, h("dt", null, words(name)), h("dd", null, percent(n / all)), h("dd", { class: "muted" }, count(n)), h("progress", { max: all, value: n, "aria-hidden": "true" })),
    ),
  );
}
