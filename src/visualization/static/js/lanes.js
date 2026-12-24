/** The pipeline, one lane per processor: its folder, what came in, and the latest result. */

import { activity, ends, filesPerStep, highest } from "./activity.js";
import { h } from "./dom.js";
import { UNKNOWN, count, duration, worked } from "./format.js";
import { fileLink, nameOf, preview } from "./file.js";
import { breakable, processorLink, when } from "./parts.js";
import { address } from "./router.js";

/** latest: the newest file of every processor, from the history and from the storage; undefined while loading */
export function lanes({ processors, series, streams, failures, step }, latest, params) {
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
      h("thead", null, h("tr", null, heading("Processor"), h("th", { scope: "col" }, h("span", { class: "scale-of-bars" }, h("span", null, times.length ? `Files per ${each}, highest ${count(top)}` : "Files"), times.length > 0 && h("span", { class: "muted" }, ends(times, step).join(" to ")))), heading("Latest file"))),
      h(
        "tbody",
        null,
        processors.map((processor, i) =>
          h(
            "tr",
            null,
            h("th", { scope: "row" }, who(processor)),
            h("td", { class: "came" }, amounts(processor, times.length ? { since: times[0] - step, until: times.at(-1) } : {}), times.length ? activity(steps[i], { times, seconds: step, top, label: processor.name, onpick: pick(processor.name) }) : null),
            h("td", { class: "latest" }, result(processor.name, latest, params)),
          ),
        ),
      ),
    ),
  );
}

/** A bar leads to the files it stands for. The figures above it do the same for the keyboard. */
export const pick = (processor) => (since, until) => (location.hash = address("files", { processor, since, until }));

function who({ name, directories }) {
  return [
    h("div", { class: "name" }, processorLink(name)),
    directories.length ? directories.map(({ path }) => h("div", { class: "from mono" }, breakable(path))) : h("div", { class: "from" }, "No folder"),
  ];
}

function amounts(processor, period) {
  const { name, failed, duration_ms: ms } = processor;
  const files = (which) => ({ href: address("files", { processor: name, ...which, ...period }) });
  const all = worked(processor);
  return h(
    "div",
    { class: "amounts" },
    h(all > 0 ? "a" : "span", all > 0 && files({}), h("strong", null, all === null ? UNKNOWN : count(all)), all === 1 ? " file" : " files"),
    failed > 0 ? h("a", { class: "danger", ...files({ state: "failed" }) }, `${count(failed)} failed`) : failed === null && h("span", { class: "muted" }, "failures unknown"), // None is not worth a word.
    ms !== null && h("span", { class: "muted per-file" }, `${duration(ms)} per file`),
  );
}

function result(name, { newest, stored }, params) {
  const say = (text) => h("span", { class: "muted" }, text);
  if (!newest || !stored) return say("Loading");
  const file = newest.data?.files.find((one) => one.processor_name === name) ?? fromStorage(stored.data?.tasks.find((task) => task.processor_name === name));
  if (!file) return say(newest.ok && stored.ok && newest.data.complete && stored.data.complete ? "None yet" : "Unknown");
  return fileLink(
    file,
    address("overview", { ...params, file: file.task_id }),
    file.task_id === params.file,
    preview(file, "newest"),
    h("span", null, h("span", { class: "open" }, breakable(nameOf(file))), h("span", { class: file.error ? "danger" : "muted" }, file.error ? "Failed " : null, when(file.at))),
  );
}

/** What is older than the history that is read may still have its results in the storage. */
const fromStorage = (task) => task && { ...task, name: null, at: task.timestamp, state: "done" };
