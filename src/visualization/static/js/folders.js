/** The pipeline, one line per processor: from this folder, to this processor, with this result. */

import { activity, activityHeading, filesPerStep, highest } from "./activity.js";
import { artifactPath } from "./api.js";
import { h, svg } from "./dom.js";
import { UNKNOWN, count, duration, worked } from "./format.js";
import { breakable, when } from "./parts.js";
import { address } from "./router.js";
import { streamOf } from "./streams.js";

const folderIcon = () => svg("svg", { class: "icon", viewBox: "0 0 18 18", "aria-hidden": "true" }, svg("path", { d: "M2 4.5h5l1.5 2H16v8H2z" }));

/** latest: the answer with the most recent task of every processor; undefined while loading */
export function folders({ processors, series, streams, failures, step }, latest) {
  const times = series.map((point) => point.time);
  const idle = series.map((point) => (point.completed === null ? null : 0));
  // A processor that is not listed had no failures, provided the failures could be read at all.
  const none = series.map((point) => (point.failed === null ? null : 0));
  const steps = processors.map(({ name }) => filesPerStep(streams[name] ?? idle, failures[name] ?? none, step));
  const top = highest(steps);
  const hasTimes = times.length > 0;
  const heading = (text, style) => h("th", { scope: "col", class: style }, text);
  return h(
    "section",
    { class: "block folders", "aria-label": "Folders" },
    h(
      "table",
      null,
      h(
        "thead",
        null,
        h(
          "tr",
          null,
          heading("Folder and its processor"),
          heading(hasTimes ? activityHeading(times, step, top) : "Files over time", "when"),
          heading("Files", "num"),
          heading("Failed", "num"),
          heading("Time per file", "num"),
          heading("Latest result"),
        ),
      ),
      h(
        "tbody",
        null,
        processors.map((processor, i) =>
          h(
            "tr",
            { class: streamOf(processor.name) },
            h("th", { scope: "row", class: "route" }, route(processor)),
            h("td", { class: "when" }, hasTimes ? activity(steps[i], { times, seconds: step, top, label: processor.name }) : h("span", { class: "muted" }, UNKNOWN)),
            figure(count(worked(processor)), "files"),
            figure(count(processor.failed), "failed", processor.failed > 0 && "danger"),
            figure(duration(processor.duration_ms), "each"),
            h("td", { class: "latest" }, result(processor.name, latest)),
          ),
        ),
      ),
    ),
  );
}

/** The unit is for the phone, where the headings are left out. */
const figure = (value, unit, style) => h("td", { class: `num ${style || ""}` }, value, h("span", { class: "unit" }, ` ${unit}`));

function route({ name, directories }) {
  return [
    directories.length
      ? directories.map(({ path }) => h("span", { class: "folder", title: path }, folderIcon(), h("span", { class: "mono" }, breakable(path))))
      : h("span", { class: "folder muted" }, folderIcon(), "No folder uses it any more"),
    h("a", { class: "runs", href: address("tasks", { processor: name }) }, h("i"), h("span", null, breakable(name))),
  ];
}

function result(name, latest) {
  const say = (text) => h("span", { class: "muted" }, text);
  if (!latest) return say("Loading");
  if (!latest.ok) return say("Unknown");
  const task = latest.data.tasks.find((candidate) => candidate.processor_name === name);
  if (!task) return say(latest.data.complete ? "None yet" : "Unknown");
  const image = task.artifacts.find(({ mime }) => mime?.startsWith("image/"));
  const file = image ?? task.artifacts[0];
  return h(
    "a",
    { href: address("tasks", { processor: name, task: task.task_id, file: file.key }) },
    image
      ? h("img", { src: `/api/thumbnail/${artifactPath(image)}`, alt: "", width: 72, height: 48 })
      : h("span", { class: "file", "aria-hidden": "true" }, file.name.split(".").at(-1)),
    h("span", null, h("span", null, breakable(file.name)), h("span", { class: "muted" }, when(task.timestamp))),
  );
}
