/** What a processor wrote about a file: reports as names and values, the rest to download. */

import { artifactPath, failure } from "./api.js";
import { h } from "./dom.js";
import { drawing } from "./drawing.js";
import { bytes, number, words } from "./format.js";
import { breakable, loading } from "./parts.js";

const MOST_FACTS = 40;
const SHORT_LIST = 6;

const isPlain = (value) => value === null || typeof value !== "object";
const shown = (value) => (value === null ? "–" : typeof value === "number" ? (Number.isInteger(value) ? String(value) : number(value)) : typeof value === "boolean" ? (value ? "yes" : "no") : String(value));

/** Names and values of a report: [[name, text], ...]. What is long is only counted. Returns whether that happened. */
export function facts(data) {
  const found = [];
  let isWhole = true;
  const add = (name, value) => {
    if (isPlain(value)) found.push([name, shown(value)]);
    else if (Array.isArray(value) && value.every(isPlain) && value.length <= SHORT_LIST) found.push([name, value.map(shown).join(", ") || "none"]);
    else if (Array.isArray(value)) {
      found.push([name, `${value.length} entries`]);
      isWhole = false;
    } else for (const [key, inner] of Object.entries(value)) add(name ? `${name}.${key}` : key, inner);
  };
  add("", data);
  if (found.length > MOST_FACTS) isWhole = false;
  return { rows: found.slice(0, MOST_FACTS), isWhole };
}

/** answers: [[artifact, answer], ...] of everything that is no picture, undefined while loading */
export const pieces = (answers) => (answers ? answers.map(([file, answer]) => piece(file, answer)) : loading());

function piece(file, answer) {
  const name = file.name ?? answer.data?.name ?? "Report";
  const title = h("div", { class: "piece-title" }, h("h3", null, breakable(name)), h("a", { class: "link muted", href: `/api/artifact/${artifactPath(file)}?raw=true`, download: name }, `Download, ${bytes(file.size)}`));
  return h("section", { class: "piece", "aria-label": name }, title, content(file, name, answer));
}

function content(file, name, answer) {
  if (!answer.ok) return h("p", { class: "warning" }, failure(answer, "The content is"));
  const { render_type: type, data } = answer.data;
  if (type === "preview") return h("div", { class: "drawn" }, drawing(data, true));
  if (type !== "json") return h("p", { class: "muted" }, "There is no preview for this type of file.");
  const { rows, isWhole } = facts(data);
  return [
    h("dl", { class: "facts-list" }, rows.map(([key, text]) => h("div", null, h("dt", null, words(key || "value")), h("dd", null, text)))),
    !isWhole && h("details", { id: `whole-${file.key}` }, h("summary", null, "Show the whole file"), h("pre", { tabindex: "0", "aria-label": name }, JSON.stringify(data, null, 2))),
  ];
}
