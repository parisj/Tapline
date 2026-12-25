/** The building blocks shared by the pages. */

import { h, svg } from "./dom.js";
import { ago, words } from "./format.js";
import { address } from "./router.js";

/** The top of a page: where the reader is, what applies to the whole page, and in a few words what it holds. */
export const heading = (title, controls, parent, tabs, about) =>
  h(
    "div",
    { class: `head ${tabs ? "has-tabs" : ""}` },
    parent && h("p", { class: "parent" }, parent),
    h("div", { class: "head-row" }, h("h1", { tabindex: "-1" }, title), controls),
    about && h("p", { class: "head-about muted" }, about),
    tabs,
  );

/** The parts of a page that is too much for one: [[value, text], ...] */
export const tabs = (label, options, chosen, hrefOf) =>
  h("nav", { class: "tabs", "aria-label": label }, options.map(([value, text]) => h("a", { href: hrefOf(value), "aria-current": value === chosen && "true" }, text)));

/** One subject of a page: on the left what it is and what can be done, on the right the content. */
export const part = (title, about, ...content) =>
  h("section", { class: "part", "aria-label": title }, h("div", { class: "about" }, h("h2", null, title), about), h("div", { class: "content" }, content));

/** A text to take along. Without HTTPS a browser does not let a page copy, so the text is selected instead. */
export function copyable(text, label = "Copy") {
  const code = h("code", { class: "command" }, text);
  const button = h(
    "button",
    {
      class: "button",
      type: "button",
      onclick: async () => {
        try {
          await navigator.clipboard.writeText(text);
          button.textContent = "Copied";
        } catch {
          getSelection().selectAllChildren(code);
          button.textContent = "Selected";
        }
      },
    },
    label,
  );
  return h("div", { class: "copyable" }, code, button);
}

export const notice = (text) => h("p", { class: "notice", role: "status" }, text);

export const empty = (text) => h("p", { class: "empty" }, text);

export const loading = () => h("p", { class: "empty" }, "Loading");

/** A time that stays current without drawing the page again: see refreshTimes. */
export const when = (time) => h("time", { datetime: time }, ago(time));

export function refreshTimes(root) {
  for (const element of root.querySelectorAll("time[datetime]")) element.textContent = ago(element.getAttribute("datetime"));
}

/** Long names may break after an underscore, a dot or a dash, and only then in the middle of a word. */
export const breakable = (name) => name.split(/(?<=[_.-])/).flatMap((part, i) => (i ? [h("wbr"), part] : [part]));

/** The page of a processor: what it did, how it is set, and which folders it watches. */
export const processorLink = (name, ...content) => h("a", { href: address("processors", { processor: name }), title: name }, content.length ? content : words(name));

/** title: a text, or a text and what stands next to it, such as a button */
export function block(title, ...content) {
  const [text, action] = [title].flat();
  const name = text && h("h2", null, text);
  return h("section", { class: "block" }, action ? h("div", { class: "titled" }, name, action) : name, content);
}

export const link = (page, params, ...content) => h("a", { href: address(page, params) }, content);

/** Links of which one is chosen, such as a time range. */
export function choice(label, options, chosen, hrefOf) {
  return h(
    "nav",
    { class: "choice", "aria-label": label },
    options.map(([value, text]) => h("a", { href: hrefOf(value), "aria-current": value === chosen && "true" }, text)),
  );
}

export function select(id, label, options, chosen, onchoose) {
  return h(
    "label",
    { for: id },
    label,
    h(
      "select",
      { id, onchange: (event) => onchoose(event.target.value) },
      // An address can name something that no longer exists. Show it, so that the filter explains the empty list.
      (options.some(([value]) => value === chosen) ? options : [...options, [chosen, chosen]]).map(([value, text]) => h("option", { value, selected: value === chosen }, text)),
    ),
  );
}

/** Named numbers: [[name, text, class?], ...] */
export const figures = (items) =>
  h(
    "dl",
    { class: "figures" },
    items.map(([name, value, style]) => h("div", null, h("dt", null, name), h("dd", { class: style }, value))),
  );

/** columns: [{ name, cell(row), num?, wide? }]. A wide column is left out on narrow screens. */
export const table = (label, columns, rows, look = "") => grouped(label, columns, [{ rows }], look);

/** The same with a title above each group of rows: [{ title?, rows }] */
export function grouped(label, columns, groups, look = "") {
  const style = ({ num, wide, style: own }) => [num && "num", wide && "wide", own].filter(Boolean).join(" ") || null;
  return h(
    "div",
    { class: `scroll ${look}`, role: "region", "aria-label": label, tabindex: "0" },
    h(
      "table",
      null,
      h("thead", null, h("tr", null, columns.map((column) => h("th", { scope: "col", class: style(column) }, column.name)))),
      groups.map(({ title, rows }) =>
        h(
          "tbody",
          null,
          title && h("tr", { class: "group" }, h("th", { colspan: columns.length, scope: "rowgroup" }, title)),
          rows.map((row) => h("tr", null, columns.map((column) => h("td", { class: style(column) }, column.cell(row))))),
        ),
      ),
    ),
  );
}

/** Stands where there is no picture. */
export const documentIcon = () => svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, svg("path", { d: "M6.5 3.5h7l4 4v13h-11zM13.5 3.5v4h4M9 11.5h6M9 14.5h6M9 17.500h4" }));

export const INCOMPLETE = "The storage holds more files than are read here, so something is missing.";

export const OLDER = "There are results from before the storage was reorganised. They are not shown. To bring them back, run: pixi run migrate-storage";

export const UNREAD = "What was measured is unknown: the storage cannot be read.";

/** Why figures are missing. The keys come from the server. */
export const MISSING = {
  prometheus_unreachable: "Prometheus does not answer, so the figures are unknown.",
  no_pipeline_data: "The pipeline has not reported in this period, so the figures are unknown.",
};
