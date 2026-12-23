/** What did a task produce? */

import { artifactPath, failure, get } from "../api.js";
import { h } from "../dom.js";
import { bytes, plural, shortId } from "../format.js";
import { choice, empty, heading, loading, notice, select, when } from "../parts.js";
import { address } from "../router.js";

const PAGE = 25;
const MAX = 200;

export const title = ({ task }) => (task ? `Task ${shortId(task)}` : "Tasks");

export function load({ processor, task, file, limit = PAGE }) {
  const parts = { tasks: get("tasks", { processor, limit }), processors: get("pipeline/processors") };
  if (task) {
    parts.artifacts = get(`tasks/${encodeURIComponent(task)}/artifacts`);
    parts.preview = parts.artifacts.then(async ({ data }) => {
      const files = data?.artifacts ?? [];
      const chosen = files.find(({ key }) => key === file) ?? files[0];
      return { chosen, content: chosen ? await get(`artifacts/view/${artifactPath(chosen)}`) : null };
    });
  }
  return parts;
}

export function render({ tasks, processors, artifacts, preview }, params) {
  const { processor = "", task } = params;
  const names = (processors?.data?.processors ?? []).map(({ name }) => [name, name]);
  const filter = select("processor", "Processor", [["", "All processors"], ...names], processor, (value) => {
    location.hash = address("tasks", { processor: value });
  });
  return [
    heading("Tasks"),
    h("div", { class: `filters ${task ? "wide" : ""}` }, filter),
    h(
      "div",
      { class: `split ${task ? "open" : ""}` },
      h("div", { class: "tasks" }, tasks ? list(tasks, params) : loading()),
      task && detail(artifacts, preview, params),
    ),
    h("p", { class: "small muted empty" }, "Only tasks that stored a file are listed. The overview counts failed tasks."),
  ];
}

function list(result, params) {
  if (!result.ok) return notice(failure(result, "The tasks are"));
  const { tasks, complete } = result.data;
  if (!tasks.length) return empty("No results yet.");
  const limit = Number(params.limit ?? PAGE);
  const row = (task) =>
    h(
      "li",
      null,
      h(
        "a",
        { href: address("tasks", { ...params, task: task.task_id, file: null }), "aria-current": task.task_id === params.task && "true" },
        h("span", { class: "mono", title: task.task_id }, shortId(task.task_id)),
        h("span", { class: "small muted" }, when(task.timestamp)),
        h("span", { class: "small muted" }, task.processor_name),
        h("span", { class: "small muted" }, plural(task.artifacts.length, "file")),
      ),
    );
  const more = tasks.length >= limit && limit < MAX;
  return [
    !complete && notice("The storage holds more files than are read here, so some tasks are missing."),
    h("ul", { class: "list" }, tasks.map(row)),
    more && h("a", { class: "button", href: address("tasks", { ...params, limit: Math.min(MAX, limit * 2) }) }, "Show more"),
  ];
}

function detail(artifacts, preview, params) {
  const head = [
    h("a", { class: "back narrow", href: address("tasks", { processor: params.processor }) }, "All tasks"),
    h("h2", { class: "mono id" }, params.task),
  ];
  const article = (...content) => h("article", { class: "detail" }, head, content);
  if (!artifacts) return article(loading());
  if (!artifacts.ok) return article(notice(failure(artifacts, "The files are")));
  const files = artifacts.data.artifacts;
  if (!files.length) return article(empty("This task has no stored files."));
  if (!preview) return article(loading());
  const { chosen, content } = preview;
  return article(
    choice("Files", files.map((file) => [file.key, file.name]), chosen.key, (key) => address("tasks", { ...params, file: key })),
    show(content, chosen),
    h("a", { class: "button", href: `/api/artifact/${artifactPath(chosen)}?raw=true`, download: chosen.name }, `Download (${bytes(chosen.size)})`),
  );
}

function show(result, file) {
  if (!result.ok) return notice(failure(result, "The content is"));
  const { render_type: type, data } = result.data;
  if (type === "image") return h("img", { src: data.data_uri, alt: file.name });
  if (type === "json") return h("pre", { tabindex: "0", "aria-label": file.name }, JSON.stringify(data, null, 2));
  return empty("There is no preview for this type of file.");
}
