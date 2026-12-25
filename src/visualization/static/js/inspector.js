/** One file beside the page: its picture, what was measured, and how it was processed. The page stays where it is. */

import { artifactPath, failure, get } from "./api.js";
import { drawing, isPicture, previewOf } from "./drawing.js";
import { h, svg } from "./dom.js";
import { isImage, nameOf, state } from "./file.js";
import { duration, moment, words } from "./format.js";
import { breakable, loading, notice } from "./parts.js";
import { pieces } from "./result.js";
import { address } from "./router.js";

const PAUSE_MS = 90; // Held arrow keys pass many files. Only the one they stop at is loaded.
const MOST_FILES = 8;
const WAITING = Symbol("not known yet");

const icon = (path) => svg("svg", { viewBox: "0 0 16 16", "aria-hidden": "true" }, svg("path", { d: path }));
const tool = (label, path, onclick) => h("button", { class: "tool", type: "button", "aria-label": label, title: label, onclick }, icon(path));

/** panel: the element; close() and step(by) change the address, and that calls show() again */
export function createInspector(panel, { close, step }) {
  let current = null;
  let timer;

  function show(id) {
    if (id === (current?.id ?? undefined)) return;
    clearTimeout(timer);
    const wasOpen = current !== null;
    current = id ? { id, answer: undefined, contents: undefined, original: undefined, side: "result" } : null;
    panel.hidden = !id;
    draw();
    panel.scrollTo(0, 0);
    if (id) timer = setTimeout(load, wasOpen ? PAUSE_MS : 0, current);
  }

  async function load(target) {
    const draws = () => target === current && draw();
    target.answer = await read(target.id);
    draws();
    const reports = (target.answer.data?.artifacts ?? []).filter((one) => !isImage(one)).slice(0, MOST_FILES);
    target.contents = await Promise.all(reports.map(async (one) => [one, await get(`artifacts/view/${artifactPath(one)}`)]));
    draws();
  }

  /** A file that is still being worked on changes. All others stay as they are. */
  function refresh() {
    const isDone = ["done", "failed"].includes(current?.answer?.data?.state);
    if (current && !isDone) load(current);
  }

  function draw() {
    if (!current) return panel.replaceChildren();
    const held = panel.contains(document.activeElement) ? document.activeElement.getAttribute("aria-label") : null;
    const { answer } = current;
    const file = answer?.data;
    panel.replaceChildren(
      h(
        "header",
        { class: "inspector-head" },
        h("h2", null, file ? breakable(nameOf(file)) : answer ? "File" : ""),
        tool("Previous file", "M4 10l4-4 4 4", () => step(-1)),
        tool("Next file", "M4 6l4 4 4-4", () => step(1)),
        h("button", { class: "tool close", type: "button", "aria-label": "Close", title: "Close", onclick: close }, icon("M4 4l8 8M12 4l-8 8"), icon("M10 3.500L5.500 8l4.500 4.500")),
      ),
      h("div", { class: "inspector-body" }, (file ? about(file, current) : [answer ? notice(reason(answer)) : loading()]).flat(Infinity).filter(Boolean)),
    );
    if (held) [...panel.querySelectorAll("[aria-label]")].find((one) => one.getAttribute("aria-label") === held)?.focus();
  }

  function about(file, target) {
    return [
      stage(file, target),
      choices(file, target),
      file.error && h("p", { class: "why-failed" }, file.error),
      pieces(target.contents),
      facts(file),
    ];
  }

  /** The pictures there are: [[key, name, address], ...]. What the processor drew comes first, then the file itself. */
  function pictures(file, target) {
    const drawn = file.artifacts.filter(isImage);
    const original = `/api/files/${file.task_id}/picture`;
    if (target.original === undefined) isPicture(file.name) ? probe(original, target) : sketch(file, target);
    return [...drawn.map((one, i) => [`${i || "result"}`, drawn.length > 1 ? `Result ${i + 1}` : "Result", `/api/artifact/${artifactPath(one)}?raw=true`]), ...(target.original && target.original !== WAITING ? [["original", "Original", target.original]] : [])];
  }

  const chosenOf = (views, { side }) => views.find(([key]) => key === side) ?? views[0];

  function stage(file, target) {
    const views = pictures(file, target);
    // The place is kept until it is known whether there is a picture, so that nothing jumps.
    if (!views.length) return target.original === WAITING && h("div", { class: "stage" });
    const [chosen, , source] = chosenOf(views, target);
    if (typeof source !== "string") return h("div", { class: "stage", role: "img", "aria-label": `The file ${nameOf(file)}` }, source);
    return h("div", { class: "stage" }, h("img", { src: source, alt: `${chosen === "original" ? "The file" : "The result"} ${nameOf(file)}` }));
  }

  /** Below the picture: which one, and the way to what made it. */
  function choices(file, target) {
    const views = pictures(file, target);
    const choose = (key) => () => {
      target.side = key;
      draw();
    };
    const { processor_name: processor } = file;
    return h(
      "div",
      { class: "line-up" },
      views.length > 1 && h("div", { class: "choice", role: "group", "aria-label": "Picture" }, views.map(([key, text]) => h("button", { type: "button", "aria-pressed": String(key === chosenOf(views, target)[0]), "aria-label": text, onclick: choose(key) }, text))),
      processor && h("a", { class: "button", href: address("processors", { processor, tab: "settings", file: file.task_id }) }, "Settings"),
    );
  }

  /** Whether the file is still in its folder is only known when it is asked for. */
  function probe(source, target) {
    target.original = WAITING;
    const image = new Image();
    const answer = (found) => () => {
      target.original = found;
      if (target === current) draw();
    };
    image.addEventListener("load", answer(source));
    image.addEventListener("error", answer(null));
    image.src = source;
  }

  /** What is no picture is drawn from what the server says about it. */
  async function sketch(file, target) {
    target.original = WAITING;
    const { ok, data } = await previewOf(file.task_id);
    target.original = ok ? drawing(data, true) : null;
    if (target === current) draw();
  }

  followSwipes(panel, step);
  return { show, refresh };
}

const FAR = 60; // px

/** A finger that moves sideways goes to the next file, as in an album. Up and down still scrolls. */
function followSwipes(panel, step) {
  let start = null;
  panel.addEventListener("touchstart", ({ touches }) => (start = touches.length === 1 ? touches[0] : null), { passive: true });
  panel.addEventListener("touchend", ({ changedTouches: [end] }) => {
    if (!start) return;
    const [x, y] = [end.clientX - start.clientX, end.clientY - start.clientY];
    start = null;
    if (Math.abs(x) > FAR && Math.abs(x) > 2 * Math.abs(y)) step(x < 0 ? 1 : -1);
  });
}

/** What is older than the part of the history that is read may still have its results in the storage. */
async function read(id) {
  const answer = await get(`files/${encodeURIComponent(id)}`);
  if (answer.status !== 404) return answer;
  const stored = await get(`tasks/${encodeURIComponent(id)}/artifacts`);
  const artifacts = stored.data?.artifacts ?? [];
  if (!stored.ok || !artifacts.length) return stored.ok ? answer : stored;
  return { ok: true, status: 200, data: { task_id: id, name: null, state: "done", artifacts, at: artifacts[0].last_modified } };
}

const reason = (answer) => (answer.status === 404 ? "This file is older than what is listed here, and it left no results." : failure(answer, "What became of the file is"));

function facts(file) {
  const { processor_name: processor, processor_version: version, folder, at, duration_ms: ms, task_id: id } = file;
  const links = processor && [
    h("a", { class: "link", href: address("processors", { processor, file: id }) }, words(processor)),
    version && h("span", { class: "muted" }, ` ${version}`),
  ];
  const rows = [
    ["State", state(file)],
    ["Finished", at && moment(Date.parse(at) / 1000)],
    ["Duration", ms && duration(ms)],
    ["Processor", links],
    ["Folder", folder && breakable(folder)],
    ["Task", h("span", { class: "mono" }, id)],
  ];
  return h("dl", { class: "facts-list one" }, rows.filter(([, value]) => value).map(([name, value]) => h("div", null, h("dt", null, name), h("dd", null, value))));
}
