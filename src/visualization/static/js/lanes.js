/** The pipeline, one lane per processor: its folder, what came in, and the latest result. */

import { activity, ends, filesPerStep, highest } from "./activity.js";
import { artifactPath } from "./api.js";
import { h } from "./dom.js";
import { UNKNOWN, count, duration, worked } from "./format.js";
import { breakable, documentIcon, processorLink, when } from "./parts.js";
import { address } from "./router.js";

/** latest: the most recent task of every processor, undefined while loading */
export function lanes({ processors, series, streams, failures, step }, latest) {
  const times = series.map((point) => point.time);
  const idle = series.map((point) => (point.completed === null ? null : 0));
  // A processor that is not listed had no failures, provided the failures could be read at all.
  const none = series.map((point) => (point.failed === null ? null : 0));
  const steps = processors.map(({ name }) => filesPerStep(streams[name] ?? idle, failures[name] ?? none, step));
  const top = highest(steps);
  const each = step === 60 ? "minute" : `${step / 60} minutes`;
  const heading = (text) => h("th", { scope: "col" }, text);
  return h(
    "section",
    { class: "block", "aria-label": "Processors" },
    h(
      "table",
      { class: "lanes" },
      h("thead", null, h("tr", null, heading("Processor"), heading(times.length ? `Files per ${each}, highest ${count(top)}` : "Files"), heading("Latest result"))),
      h(
        "tbody",
        null,
        processors.map((processor, i) =>
          h(
            "tr",
            null,
            h("th", { scope: "row" }, who(processor)),
            h("td", { class: "came" }, amounts(processor), times.length ? [activity(steps[i], { times, seconds: step, top, label: processor.name }), axis(times, step)] : null),
            h("td", { class: "latest" }, result(processor.name, latest)),
          ),
        ),
      ),
    ),
  );
}

function who({ name, directories }) {
  return [
    h("div", { class: "name" }, processorLink(name)),
    directories.length ? directories.map(({ path }) => h("div", { class: "from mono" }, breakable(path))) : h("div", { class: "from" }, "No folder"),
  ];
}

function amounts(processor) {
  const { failed, duration_ms: ms } = processor;
  const all = worked(processor);
  return h(
    "div",
    { class: "amounts" },
    h("span", null, h("strong", null, all === null ? UNKNOWN : count(all)), all === 1 ? " file" : " files"),
    h("span", { class: failed > 0 ? "danger" : "muted" }, failed === null ? "failures unknown" : failed > 0 ? `${count(failed)} failed` : "none failed"),
    h("span", { class: "muted" }, ms === null ? null : `${duration(ms)} per file`),
  );
}

const axis = (times, step) => h("div", { class: "axis-of-time", "aria-hidden": "true" }, ends(times, step).map((text) => h("span", null, text)));

function result(name, latest) {
  const say = (text) => h("span", { class: "muted" }, text);
  if (!latest) return say("Loading");
  if (!latest.ok) return say("Unknown");
  const task = latest.data.tasks.find((candidate) => candidate.processor_name === name);
  if (!task) return say(latest.data.complete ? "None yet" : "Unknown");
  const image = task.artifacts.find(({ mime }) => mime?.startsWith("image/"));
  return h(
    "a",
    { href: address("tasks", { processor: name, task: task.task_id }) },
    image ? h("img", { src: `/api/thumbnail/${artifactPath(image)}`, alt: "", width: 108, height: 72 }) : h("span", { class: "document" }, documentIcon()),
    h("span", null, h("span", { class: "open" }, image ? "Picture" : "Report"), h("span", { class: "muted" }, when(task.timestamp))),
  );
}
