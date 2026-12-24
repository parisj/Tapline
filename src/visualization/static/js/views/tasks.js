/** What did a file produce? A list of finished files, and everything one of them produced. */

import { artifactPath, failure, get } from "../api.js";
import { h } from "../dom.js";
import { moment } from "../format.js";
import { INCOMPLETE, breakable, documentIcon, empty, heading, loading, notice, processorLink, select, when } from "../parts.js";
import { result } from "../result.js";
import { address } from "../router.js";

const PAGE = 25;
const MAX = 200;
const MOST_FILES = 8;

export const title = ({ task }) => (task ? "Task" : "Tasks");

/** Where list and content fit side by side. The same width as in the style sheet. */
const hasRoom = () => matchMedia("(min-width: 64rem)").matches;

export function load({ processor, task, limit = PAGE }) {
  const parts = { tasks: get("tasks", { processor, limit }), processors: get("pipeline/processors") };
  if (task) {
    parts.artifacts = get(`tasks/${encodeURIComponent(task)}/artifacts`);
    parts.contents = parts.artifacts.then(({ data }) => Promise.all((data?.artifacts ?? []).slice(0, MOST_FILES).map((file) => get(`artifacts/view/${artifactPath(file)}`))));
  }
  return parts;
}

/** With room for both, the newest task is open right away. The address says which, so that it stays. */
function openNewest(tasks, params) {
  const newest = tasks?.data?.tasks[0];
  if (params.task || !newest || !hasRoom()) return;
  history.replaceState(null, "", address("tasks", { ...params, task: newest.task_id }));
  dispatchEvent(new HashChangeEvent("hashchange"));
}

export function render({ tasks, processors, artifacts, contents }, params) {
  const { processor = "", task } = params;
  queueMicrotask(() => openNewest(tasks, params));
  const names = (processors?.data?.processors ?? []).map(({ name }) => [name, name]);
  const filter = select("processor", "Processor", [["", "All processors"], ...names], processor, (value) => {
    location.hash = address("tasks", { processor: value });
  });
  return [
    heading("Tasks", filter),
    h(
      "div",
      { class: `split ${task ? "open" : ""}` },
      h("div", { class: "pane tasks", "data-content": processor || "all" }, tasks ? list(tasks, params) : loading()),
      task && detail(tasks, artifacts, contents, params),
    ),
  ];
}

function list(answer, params) {
  if (!answer.ok) return notice(failure(answer, "The tasks are"));
  const { tasks, complete } = answer.data;
  if (!tasks.length) return [!complete && notice(INCOMPLETE), empty("No results yet.")];
  const limit = Number(params.limit ?? PAGE);
  const row = (task) =>
    h(
      "li",
      null,
      h(
        "a",
        { href: address("tasks", { ...params, task: task.task_id }), "aria-current": task.task_id === params.task && "true" },
        picture(task),
        h("span", { class: "what" }, h("span", { class: "key" }, breakable(task.processor_name)), h("span", { class: "muted" }, when(task.timestamp))),
      ),
    );
  const more = tasks.length >= limit && limit < MAX;
  return [
    !complete && notice(INCOMPLETE),
    h("ul", { class: "list" }, tasks.map(row)),
    more && h("a", { class: "button", href: address("tasks", { ...params, limit: Math.min(MAX, limit * 2) }) }, "Show more"),
  ];
}

function picture(task) {
  const image = task.artifacts.find(({ mime }) => mime?.startsWith("image/"));
  return image ? h("img", { class: "thumb", src: `/api/thumbnail/${artifactPath(image)}`, alt: "", width: 72, height: 48, loading: "lazy" }) : h("span", { class: "thumb document" }, documentIcon());
}

function detail(tasks, artifacts, contents, params) {
  const files = artifacts?.data?.artifacts ?? [];
  const known = tasks?.data?.tasks.find(({ task_id: id }) => id === params.task);
  const name = known?.processor_name;
  const time = known?.timestamp ?? files[0]?.last_modified;
  const pane = (...content) =>
    h(
      "article",
      { class: "pane detail", "aria-label": "Result" },
      h(
        "header",
        null,
        h("a", { class: "link back", href: address("tasks", { ...params, task: null }) }, "All tasks"),
        h("h2", null, "Result", name && [" of ", processorLink(name)]),
        h("p", { class: "muted" }, time && moment(Date.parse(time) / 1000)),
      ),
      content,
      h("p", { class: "muted aside" }, "Task ", h("span", { class: "mono" }, params.task)),
    );
  if (!artifacts) return pane(loading());
  if (!artifacts.ok) return pane(notice(failure(artifacts, "The files are")));
  if (!files.length) return pane(empty("This task has no stored files."));
  return pane(result(files, contents));
}
