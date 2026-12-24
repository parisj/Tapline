/** What is said about a file wherever one is listed: its picture, how it ended, and the link that opens it. */

import { artifactPath } from "./api.js";
import { h } from "./dom.js";
import { documentIcon } from "./parts.js";

export const STATES = { done: "Done", failed: "Failed", running: "Running", waiting: "Waiting" };
const LOOK = { done: "up", failed: "down" };

export const nameOf = ({ name }) => name ?? "Name not known";

export const isImage = ({ mime }) => mime?.startsWith("image/");

export const state = (file) => h("span", { class: `state ${LOOK[file.state] ?? ""}` }, h("i", { "aria-hidden": "true" }), STATES[file.state]);

/** A small picture: what the processor drew, otherwise the file itself, otherwise a sheet of paper. */
export function preview(file, look = "thumb") {
  const drawn = file.artifacts.find(isImage);
  const none = () => h("span", { class: `${look} document` }, documentIcon());
  const image = h("img", {
    class: look,
    src: drawn ? `/api/thumbnail/${artifactPath(drawn)}` : `/api/files/${file.task_id}/picture?size=small`,
    alt: "",
    width: 72,
    height: 48,
    loading: "lazy",
    onerror: () => image.replaceWith(none()),
  });
  return image;
}

/** Opens the file beside the page. The attributes let the arrow keys go from one to the next. */
export const fileLink = (file, href, isOpen, ...content) =>
  h("a", { href, "data-file": file.task_id, "aria-current": isOpen && "true" }, content);
