/** What a task stored, all of it at once: pictures as pictures, reports as names and values, the rest to download. */

import { artifactPath, failure } from "./api.js";
import { h } from "./dom.js";
import { bytes, number } from "./format.js";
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

const isImage = ({ mime }) => mime?.startsWith("image/");

/** files: the artifacts of the task; contents: their answers in the same order, undefined while loading */
export function result(files, contents) {
  const all = files.map((file, i) => ({ file, answer: contents?.[i] }));
  const [pictures, others] = [all.filter(({ file }) => isImage(file)), all.filter(({ file }) => !isImage(file))];
  return [...pictures, ...others].map(({ file, answer }) => piece(file, answer));
}

function piece(file, answer) {
  const title = h("div", { class: "piece-title" }, h("h3", null, breakable(file.name)), h("a", { class: "link muted", href: `/api/artifact/${artifactPath(file)}?raw=true`, download: file.name }, `Download, ${bytes(file.size)}`));
  return h("section", { class: "piece", "aria-label": file.name }, title, content(file, answer));
}

function content(file, answer) {
  if (!answer) return loading();
  if (!answer.ok) return h("p", { class: "warning" }, failure(answer, "The content is"));
  const { render_type: type, data } = answer.data;
  if (type === "image") return h("img", { class: "shown", src: data.data_uri, alt: file.name });
  if (type !== "json") return h("p", { class: "muted" }, "There is no preview for this type of file.");
  const { rows, isWhole } = facts(data);
  return [
    h("dl", { class: "facts-list" }, rows.map(([name, text]) => h("div", null, h("dt", null, breakable(name || "value")), h("dd", null, text)))),
    !isWhole && h("details", { id: `whole-${file.key}` }, h("summary", null, "Show the whole file"), h("pre", { tabindex: "0", "aria-label": file.name }, JSON.stringify(data, null, 2))),
  ];
}
