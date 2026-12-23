/** Which processor watches which folder, and one processor in detail: what it did and how it is set. */

import { activity, activityHeading, filesPerStep, highest } from "../activity.js";
import { failure, get } from "../api.js";
import { columns } from "../charts.js";
import { h } from "../dom.js";
import { clock, count, duration, percent, worked } from "../format.js";
import { MISSING, block, breakable, choice, empty, figures, heading, link, loading, notice, processorLink, table } from "../parts.js";
import { address } from "../router.js";
import { currentUser, editLink, mayEdit, needsEditor } from "../session.js";
import { STATES, problems, settingsTable } from "../setup.js";
import { settingsForm } from "../settingsform.js";

const RANGES = [["1h", "1 hour"], ["6h", "6 hours"], ["24h", "24 hours"]];

export const title = ({ processor }) => processor ?? "Processors";

export const load = ({ range = "24h", edit }) => (edit ? { setup: get("setup"), user: currentUser() } : { processors: get("overview", { range }), setup: get("setup"), user: currentUser() });

export function render({ processors: result, setup, user }, { range = "24h", processor, edit }) {
  if (processor && edit) return editing(setup, user, processor, edit);
  const ranges = choice("Time range", RANGES, range, (value) => address("processors", { processor, range: value }));
  return processor ? detail(result, setup, user, processor, ranges) : list(result, ranges);
}

/** Files of one processor per step. Not being listed means it had none, provided the numbers could be read at all. */
function filesOf(name, { series, streams, failures, step }) {
  const none = (field) => series.map((point) => (point[field] === null ? null : 0));
  return filesPerStep(streams[name] ?? none("completed"), failures[name] ?? none("failed"), step);
}

function list(result, ranges) {
  const head = heading("Processors", ranges);
  if (!result) return [head, loading()];
  if (!result.ok) return [head, notice(failure(result, "The processors are"))];
  const { data } = result;
  if (!data.processors.length) return [head, empty(["No processor is configured. ", h("a", { class: "link", href: address("setup") }, "Setup says how to add one.")])];
  const times = data.series.map((point) => point.time);
  const steps = new Map(data.processors.map(({ name }) => [name, filesOf(name, data)]));
  const top = highest([...steps.values()]);
  return [
    head,
    !data.available && notice(MISSING[data.reason]),
    block(
      null,
      table(
        "Processors",
        [
          { name: "Processor", cell: ({ name, versions }) => [processorLink(name), h("div", { class: "muted under" }, versions.join(", "))] },
          { name: "Watches", wide: true, cell: ({ directories }) => h("ul", null, directories.map(({ path }) => h("li", { class: "mono" }, path))) },
          {
            name: times.length ? activityHeading(times, data.step, top) : "Files over time",
            wide: true,
            style: "when",
            cell: ({ name }) => times.length > 0 && activity(steps.get(name), { times, seconds: data.step, top, label: name }),
          },
          { name: "Files", num: true, cell: (row) => count(worked(row)) },
          { name: "Failed", num: true, cell: ({ failed }) => h("span", { class: failed > 0 && "danger" }, count(failed)) },
          { name: "Success", num: true, wide: true, cell: ({ success_rate }) => percent(success_rate) },
          { name: "Time per file", num: true, wide: true, cell: ({ duration_ms }) => duration(duration_ms) },
        ],
        data.processors,
      ),
    ),
  ];
}

function detail(result, setup, user, name, ranges) {
  const parent = link("processors", {}, "Processors");
  return [heading(breakable(name), ranges, parent), intro(setup, name), results(result, name), configuration(setup, user, name), history(result, name)];
}

function intro(setup, name) {
  const known = setup?.data?.processors.filter((candidate) => candidate.name === name) ?? [];
  return h(
    "section",
    { class: "block line-up", "aria-label": "About" },
    known.length > 0 && h("p", null, known[0].description),
    h("span", { class: "line-up" }, h("a", { class: "button", href: address("tasks", { processor: name }) }, "Tasks"), h("a", { class: "button", href: address("metrics", { processor: name }) }, "Metrics")),
  );
}

function results(result, name) {
  if (!result) return loading();
  if (!result.ok) return notice(failure(result, "The figures are"));
  const { data } = result;
  const row = data.processors.find((candidate) => candidate.name === name) ?? {};
  return [
    !data.available && notice(MISSING[data.reason]),
    figures([
      ["Files", count(worked(row))],
      ["Failed", count(row.failed), row.failed > 0 && "danger"],
      ["Success rate", percent(row.success_rate)],
      ["Time per file", duration(row.duration_ms)],
    ]),
  ];
}

function configuration(setup, user, name) {
  if (!setup) return block("Settings", loading());
  if (!setup.ok) return block("Settings", notice(failure(setup, "The settings are")));
  const { data } = setup;
  const folders = data.folders.filter(({ processor }) => processor === name);
  const isUpToDate = data.state === "applied";
  return [
    !isUpToDate && notice([STATES[data.state][1], problems(data)]),
    folders.length ? folders.map((folder) => settled(folder, data.root, user)) : unused(data.processors.filter((candidate) => candidate.name === name)),
  ];
}

const unused = (known) => [
  block("Settings", h("p", { class: "muted" }, "No folder uses this processor. ", h("a", { class: "link", href: address("setup") }, "Setup says how to add one."))),
  known.map(({ version, settings }) => settings.length > 0 && block(`Defaults of version ${version}`, settingsTable("Default settings", settings))),
];

const settled = ({ key, path, file, version, processor, settings }, root, user) =>
  h(
    "div",
    { class: "settled" },
    block(
      ["Settings", settings.length > 0 && editLink(user, address("processors", { processor, edit: key }))],
      settings.length ? settingsTable(`Settings for ${path}`, settings) : h("p", { class: "muted" }, "This processor has no settings."),
    ),
    block(
      "Where it is set",
      h(
        "dl",
        { class: "stack" },
        fact("Folder", h("code", null, path)),
        fact("Version", version),
        fact("Settings file", h("code", null, `${root}/${file}`)),
        fact("To use a change", "Restart the pipeline. It reads the file when it starts."),
      ),
    ),
  );

/** The form for the settings of one folder. Two folders can share a file, and then both change. */
function editing(setup, user, name, key) {
  const parent = processorLink(name);
  const head = heading("Edit settings", null, parent);
  if (!setup || user === undefined) return [head, loading()];
  if (!setup.ok) return [head, notice(failure(setup, "The settings are"))];
  const { folders, root } = setup.data;
  const folder = folders.find((candidate) => candidate.key === key && candidate.processor === name);
  if (!folder) return [head, empty("This folder does not use the processor any more.")];
  const others = folders.filter(({ file, key: other }) => file === folder.file && other !== key).map(({ path }) => path);
  return [
    head,
    mayEdit(user)
      ? block(null, settingsForm({ files: [folder], root, back: address("processors", { processor: name }), note: others.length > 0 && `The same file is used by ${others.join(", ")}. The change applies there too.` }))
      : needsEditor(user),
  ];
}

const fact = (name, ...content) => h("div", null, h("dt", { class: "muted" }, name), h("dd", null, content));

function history(result, name) {
  if (!result?.ok || !result.data.series.length) return null;
  const { series, step } = result.data;
  const steps = filesOf(name, result.data);
  const failed = steps.map((one) => one?.failed ?? null);
  const label = step === 60 ? "Files per minute" : `Files per ${step / 60} minutes`;
  return block(
    label,
    columns({
      label,
      x: series.map((point) => point.time),
      xName: "Time",
      series: [
        { name: "completed", values: steps.map((one) => one?.completed ?? null) },
        ...(failed.some((value) => value !== null) ? [{ name: "failed", look: "failed", values: failed }] : []),
      ],
      formatX: clock,
    }),
  );
}
