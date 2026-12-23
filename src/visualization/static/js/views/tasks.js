/** What did a task produce? */

import { artifactPath, get } from "../api.js";
import { draw } from "../charts.js";
import { h } from "../dom.js";
import { ago, bytes, number, plural, shortId } from "../format.js";
import { choice, empty, figures, heading, notice, select } from "../parts.js";
import { address } from "../router.js";
import { fromPlotly } from "../scale.js";

const PAGE = 25;
const MAX = 200;

export const title = ({ task }) => (task ? `Task ${shortId(task)}` : "Tasks");

export async function load({ processor, task, file, limit = PAGE }) {
  const [tasks, processors, artifacts] = await Promise.all([
    get("tasks", { processor, limit }),
    get("pipeline/processors"),
    task ? get(`tasks/${encodeURIComponent(task)}/artifacts`) : null,
  ]);
  const files = artifacts?.data?.artifacts ?? [];
  const chosen = files.find(({ key }) => key === file) ?? files[0];
  const preview = chosen ? await get(`artifacts/view/${artifactPath(chosen)}`) : null;
  return { tasks, processors, artifacts, chosen, preview };
}

export function render(data, params) {
  const { processor = "", task } = params;
  const names = (data.processors.data?.processors ?? []).map(({ name }) => [name, name]);
  const filter = select("processor", "Processor", [["", "All processors"], ...names], processor, (value) => {
    location.hash = address("tasks", { processor: value });
  });
  return [
    heading("Tasks"),
    h("div", { class: `filters ${task ? "wide" : ""}` }, filter),
    data.tasks.ok
      ? h("div", { class: `split ${task ? "open" : ""}` }, list(data.tasks.data.tasks, params), task && detail(data, params))
      : notice("The storage does not answer, so the tasks are unknown."),
    h("p", { class: "small muted empty" }, "Only tasks that stored a file are listed. The overview counts failed tasks."),
  ];
}

function list(tasks, params) {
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
        h("span", { class: "small muted" }, ago(task.timestamp)),
        h("span", { class: "small muted" }, task.processor_name),
        h("span", { class: "small muted" }, plural(task.artifacts.length, "file")),
      ),
    );
  const more = tasks.length >= limit && limit < MAX;
  return h(
    "div",
    { class: "tasks" },
    h("ul", { class: "list" }, tasks.map(row)),
    more && h("a", { class: "button", href: address("tasks", { ...params, limit: Math.min(MAX, limit * 2) }) }, "Show more"),
  );
}

function detail({ artifacts, chosen, preview }, params) {
  const files = artifacts.data?.artifacts ?? [];
  const back = h("a", { class: "back narrow", href: address("tasks", { processor: params.processor }) }, "All tasks");
  const name = h("h2", { class: "mono" }, params.task);
  if (!artifacts.ok) return h("article", { class: "detail" }, back, name, notice("The storage does not answer."));
  if (!chosen) return h("article", { class: "detail" }, back, name, empty("This task has no stored files."));
  return h(
    "article",
    { class: "detail" },
    back,
    name,
    choice("Files", files.map((file) => [file.key, file.name]), chosen.key, (key) => address("tasks", { ...params, file: key })),
    show(preview, chosen),
    h("a", { class: "button", href: `/api/artifact/${artifactPath(chosen)}?raw=true`, download: chosen.name }, `Download (${bytes(chosen.size)})`),
  );
}

function show({ ok, data }, file) {
  if (!ok) return notice("This file could not be read.");
  if (data.render_type === "image") return h("img", { src: data.data.data_uri, alt: file.name });
  if (data.render_type === "json") return h("pre", { tabindex: "0", "aria-label": file.name }, JSON.stringify(data.data, null, 2));
  if (data.render_type === "stats") {
    const names = [["count", "Values"], ["mean", "Mean"], ["median", "Median"], ["std", "Std. deviation"], ["min", "Min"], ["max", "Max"]];
    return figures(names.map(([key, text]) => [text, number(data.data[key])]), "compact");
  }
  const chart = data.render_type === "plotly" && fromPlotly(data.data);
  if (chart) return draw[chart.kind]({ label: file.name, xName: "Value", formatX: number, ...chart });
  return empty("There is no preview for this type of file.");
}
