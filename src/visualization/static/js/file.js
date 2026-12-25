/** What is said about a file wherever one is listed: its picture, how it ended, and the link that opens it. */

import { artifactPath } from "./api.js";
import { h } from "./dom.js";
import { drawing, isPicture, previewOf } from "./drawing.js";
import { documentIcon } from "./parts.js";

export const STATES = { done: "Done", failed: "Failed", running: "Running", waiting: "Waiting" };
const LOOK = { done: "up", failed: "down" };

export const nameOf = ({ name }) => name ?? "Name not known";

export const isImage = ({ mime }) => mime?.startsWith("image/");

export const state = (file) => h("span", { class: `state ${LOOK[file.state] ?? ""}` }, h("i", { "aria-hidden": "true" }), STATES[file.state]);

const MOST_KEPT = 400;
/** Pictures that are on the page or were just now. Drawing the page again must not load them again: they would blink. */
const kept = new Map();

/**
 * A small picture: what the processor drew, otherwise the file itself, otherwise a sheet of paper. The frame around it has
 * the size, so that a page keeps its height while its pictures move to the one that is drawn next.
 * room: how wide it is shown, so that the browser takes a picture that is sharp there and no larger one.
 */
export function preview(file, look = "thumb", room = "(max-width: 48rem) 50vw, 6rem") {
  const drawn = file.artifacts.find(isImage);
  if (!drawn && !isPicture(file.name)) return sketch(file, look);
  const address = drawn ? `/api/thumbnail/${artifactPath(drawn)}` : `/api/files/${file.task_id}/picture`;
  const key = [look, file.task_id, address, room].join();
  if (kept.size >= MOST_KEPT) kept.clear();
  if (!kept.has(key)) kept.set(key, load(address, room, key));
  return h("span", { class: look }, kept.get(key));
}

/** A file that is no picture is drawn from what the server says about it. */
function sketch(file, look) {
  const key = [look, file.task_id, "drawing"].join();
  if (!kept.has(key)) {
    const frame = h("span", { class: look });
    kept.set(key, frame);
    previewOf(file.task_id).then(({ ok, status, data }) => {
      if (!ok && status !== 404) kept.delete(key);
      if (!ok) frame.classList.add("document");
      frame.append(ok ? drawing(data) : documentIcon());
    });
  }
  return kept.get(key);
}

function load(address, room, key) {
  const image = h("img", {
    sizes: room, // before the addresses, or the browser begins with the largest one
    srcset: `${address}?size=small 360w, ${address}?size=medium 960w`,
    src: `${address}?size=small`,
    alt: "",
    loading: "lazy",
    onerror: () => {
      kept.delete(key); // It may only have been the connection.
      image.parentElement?.classList.add("document");
      image.replaceWith(documentIcon());
    },
  });
  return image;
}

/** Opens the file beside the page. The attributes let the arrow keys go from one to the next. */
export const fileLink = (file, href, isOpen, ...content) =>
  h("a", { href, "data-file": file.task_id, "aria-current": isOpen && "true" }, content);
