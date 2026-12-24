/** All processors, and one in detail: what it does and measures, how it is set, and its code. */

import { activity, activityHeading, filesPerStep, highest } from "../activity.js";
import { failure, get } from "../api.js";
import { columns, sparkline } from "../charts.js";
import { h } from "../dom.js";
import { fileLink, nameOf, preview } from "../file.js";
import { clock, count, duration, number, percent, worked } from "../format.js";
import { pick } from "../lanes.js";
import { MISSING, block, breakable, copyable, empty, figures, heading, link, loading, notice, part, processorLink, table, tabs, when } from "../parts.js";
import { MINUTES, rangeChoice } from "../range.js";
import { address } from "../router.js";
import { currentUser, denied, editLink, includes } from "../session.js";
import { STATES, problems, settingsTable } from "../setup.js";
import { settingsForm } from "../settingsform.js";

const NEWEST = 12;

export const title = ({ processor, add }) => processor ?? (add ? "Add a processor" : "Processors");

export function load({ range, processor, tab, edit, add }) {
  const user = currentUser();
  if (add) return { user };
  if (!processor) return { processors: get("overview", { range }) };
  if (edit) return { setup: get("setup"), user };
  if (tab === "settings") return { setup: get("setup"), user };
  if (tab === "code") return { user, code: user.then((found) => (includes(found, "developer") ? get(`processors/${encodeURIComponent(processor)}/code`) : null)) };
  return { files: get("files", { processor, limit: NEWEST }), processors: get("overview", { range }), setup: get("setup"), user, metrics: get("metrics", { refresh: "true", time_range: MINUTES[range] }) };
}

export function render(parts, params) {
  const { range, processor, tab, edit, add, file } = params;
  if (add) return adding();
  const ranges = rangeChoice(range, (value) => address("processors", { processor, range: value, file }));
  if (!processor) return list(parts.processors, ranges);
  if (edit) return editing(parts.setup, parts.user, processor, edit, file);
  const views = [["", "Results"], ["settings", "Settings"], ...(includes(parts.user, "developer") || tab === "code" ? [["code", "Code"]] : [])];
  const head = heading(breakable(processor), !tab && ranges, link("processors", {}, "Processors"), tabs("Parts of the processor", views, tab ?? "", (value) => address("processors", { processor, tab: value, file })));
  if (tab === "settings") return [head, configuration(parts.setup, parts.user, processor, file)];
  if (tab === "code") return [head, source(parts.code, parts.user)];
  return [head, about(parts.setup, processor), results(parts.processors, processor), history(parts.processors, processor), newest(parts.files, params), measured(parts.metrics, processor, range)];
}

/** Files of one processor per step. Not being listed means it had none, provided the numbers could be read at all. */
function filesOf(name, { series, streams, failures, step }) {
  const none = (field) => series.map((point) => (point[field] === null ? null : 0));
  return filesPerStep(streams[name] ?? none("completed"), failures[name] ?? none("failed"), step);
}

function list(result, ranges) {
  const head = heading("Processors", [ranges, h("a", { class: "button wide", href: address("processors", { add: "1" }) }, "Add a processor")]);
  if (!result) return [head, loading()];
  if (!result.ok) return [head, notice(failure(result, "The processors are"))];
  const { data } = result;
  if (!data.processors.length) return [head, empty("No processor is configured yet.")];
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
          { name: "Processor", cell: ({ name, directories }) => [processorLink(name), h("ul", { class: "muted under" }, directories.map(({ path }) => h("li", { class: "mono" }, breakable(path))))] },
          {
            name: times.length ? activityHeading(times, data.step, top) : "Files over time",
            wide: true,
            style: "when",
            cell: ({ name }) => times.length > 0 && activity(steps.get(name), { times, seconds: data.step, top, label: name, onpick: pick(name) }),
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

const adding = () => [
  heading("Add a processor", null, link("processors", {}, "Processors")),
  part(
    "With Claude",
    null,
    h("p", null, h("a", { class: "button main", href: address("account") }, "Connect Claude")),
  ),
  part(
    "On the command line",
    null,
    copyable("pixi run new-processor part_size --folder input/parts"),
    h("p", null, "Write the measurement in ", h("code", null, "src/algorithms/part_size.py"), ", then:"),
    copyable("pixi run check-setup"),
  ),
  part("Then", null, h("p", null, "Restart the pipeline and the dashboard.")),
];

function about(setup, name) {
  const known = setup?.data?.processors.filter((candidate) => candidate.name === name) ?? [];
  if (!known.length) return null;
  const folders = setup.data.folders.filter(({ processor }) => processor === name);
  return h(
    "section",
    { class: "block", "aria-label": "About" },
    h("p", null, known[0].description),
    h("p", { class: "muted" }, folders.length ? ["Watches ", folders.map(({ path }, i) => [i > 0 && ", ", h("code", null, path)]), `. Version ${folders[0].version}.`] : "No folder uses it."),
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

/** The newest files as pictures. One that failed says so. */
function newest(result, params) {
  const title = ["Newest files", h("a", { class: "button", href: address("files", { processor: params.processor }) }, "All files")];
  if (!result) return block(title, loading());
  if (!result.ok) return block(title, notice(failure(result, "The files are")));
  const { files, complete } = result.data;
  if (!files.length) return block(title, h("p", { class: "muted" }, complete ? "None yet." : "None in the part of the history that is listed here."));
  return block(
    title,
    h(
      "ul",
      { class: "strip" },
      files.map((file) =>
        h(
          "li",
          null,
          fileLink(file, address("processors", { ...params, file: file.task_id }), file.task_id === params.file, preview(file, "newest"), h("span", { class: "key" }, breakable(nameOf(file))), h("span", { class: file.error ? "danger" : "muted" }, file.error ? "Failed " : null, when(file.at))),
        ),
      ),
    ),
  );
}

function measured(result, name, range) {
  if (!result) return block("Measurements", loading());
  if (!result.ok) return block("Measurements", notice(failure(result, "The measurements are")));
  const rows = result.data.metrics.filter((metric) => metric.processor_name === name);
  if (!rows.length) return block("Measurements", h("p", { class: "muted" }, "Nothing was measured in this period."));
  const open = (metric) => ({ metric: metric.metric_name, processor: name, version: metric.processor_version, range });
  return block(
    "Measurements",
    table(
      "Measurements",
      [
        { name: "Metric", cell: (metric) => link("metrics", open(metric), breakable(metric.metric_name)) },
        { name: "Mean over time", wide: true, cell: (metric) => sparkline(metric.trend.map(({ avg }) => avg), `Course of ${metric.metric_name}`) },
        { name: "Values", num: true, cell: (metric) => count(metric.count) },
        { name: "Mean", num: true, cell: (metric) => number(metric.avg) },
        { name: "Min", num: true, wide: true, cell: (metric) => number(metric.min) },
        { name: "Max", num: true, wide: true, cell: (metric) => number(metric.max) },
      ],
      rows,
    ),
  );
}

function configuration(setup, user, name, file) {
  if (!setup) return loading();
  if (!setup.ok) return notice(failure(setup, "The settings are"));
  const { data } = setup;
  const folders = data.folders.filter(({ processor }) => processor === name);
  return [
    data.state !== "applied" && notice([STATES[data.state][1], problems(data)]),
    folders.length ? folders.map((folder) => settled(folder, data.root, user, file)) : unused(data.processors.filter((candidate) => candidate.name === name)),
  ];
}

const unused = (known) =>
  known.map(({ name, version, settings }) =>
    part(
      `Version ${version}`,
      h("p", null, "No folder uses it"),
      copyable(`pixi run watch-folder input/${name} --processor ${name}`),
      settings.length > 0 && settingsTable("Default settings", settings),
    ),
  );

const settled = ({ key, path, file, version, processor, settings }, root, user, open) =>
  part(
    path,
    [
      h("dl", { class: "stack" }, fact("Settings file", h("code", null, `${root}/${file}`)), fact("Version", version)),
      settings.length > 0 && editLink(user, address("processors", { processor, tab: "settings", edit: key, file: open })),
    ],
    settings.length ? settingsTable(`Settings for ${path}`, settings) : h("p", { class: "muted" }, "This processor has no settings."),
  );

const fact = (name, ...content) => h("div", null, h("dt", { class: "muted" }, name), h("dd", null, content));

/** The form for the settings of one folder. Two folders can share a file, and then both change. */
function editing(setup, user, name, key, open) {
  const back = address("processors", { processor: name, tab: "settings", file: open });
  const head = heading("Edit settings", null, h("a", { href: back }, breakable(name)));
  if (!setup || user === undefined) return [head, loading()];
  if (!setup.ok) return [head, notice(failure(setup, "The settings are"))];
  if (!includes(user, "editor")) return [head, denied(user, "editor", "change settings")];
  const { folders, root } = setup.data;
  const folder = folders.find((candidate) => candidate.key === key && candidate.processor === name);
  if (!folder) return [head, empty("This folder does not use the processor any more.")];
  const others = folders.filter(({ file, key: other }) => file === folder.file && other !== key).map(({ path }) => path);
  return [
    head,
    part(
      folder.path,
      null,
      settingsForm({ files: [folder], root, back, trial: { processor: name, folder: key }, note: others.length > 0 && `The same file is used by ${others.join(", ")}. The change applies there too.` }),
    ),
  ];
}

function source(result, user) {
  if (user === undefined) return loading();
  if (!includes(user, "developer")) return denied(user, "developer", "read code");
  if (!result) return loading();
  if (!result.ok) return notice(failure(result, "The code is"));
  const { file, code, version, fingerprint } = result.data;
  return part(
    "Code",
    h("dl", { class: "stack" }, fact("File", h("code", null, file)), fact("Version", version), fact("Fingerprint", h("code", null, fingerprint))),
    h("pre", { class: "source", tabindex: "0", "aria-label": file }, code),
  );
}
