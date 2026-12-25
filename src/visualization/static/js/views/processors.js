/** All processors, and one in detail: what it does and measures, how it is set, and its code. */

import { filesPerStep } from "../activity.js";
import { failure, get } from "../api.js";
import { said } from "../attention.js";
import { stationTable } from "../board.js";
import { columns } from "../charts.js";
import { h } from "../dom.js";
import { fileLink, nameOf, preview } from "../file.js";
import { clock, count, duration, percent, plural, worked, words } from "../format.js";
import { lanes } from "../lanes.js";
import { drawings, keyOf, leading, panel, stationPanel } from "../measured.js";
import { MISSING, block, breakable, copyable, empty, figures, heading, link, loading, notice, part, processorLink, tabs, when } from "../parts.js";
import { MINUTES, rangeChoice } from "../range.js";
import { address } from "../router.js";
import { currentUser, denied, editLink, includes } from "../session.js";
import { STATES, problems, settingsTable } from "../setup.js";
import { settingsForm } from "../settingsform.js";

const NEWEST = 12;
const MOST_FOLDERS = 2; // by name; more are counted

export const title = ({ processor, station, add }) => (station ? words(station) : processor ? words(processor) : add ? "Add a processor" : "Processors");

export function load({ range, processor, station, tab, edit, add }) {
  const user = currentUser();
  if (add) return { user };
  if (!processor) {
    const metrics = get("metrics", { refresh: "true", time_range: MINUTES[range] });
    const isShown = (answer) => (metric) => leading(answer.data.metrics, metric.processor_name) === metric;
    return {
      processors: get("overview", { range }),
      newest: get("files/latest"),
      stored: get("tasks/latest"),
      metrics,
      details: metrics.then((answer) => drawings(answer, MINUTES[range], isShown(answer))),
    };
  }
  if (edit) return { setup: get("setup"), user };
  if (tab === "settings") return { setup: get("setup"), user };
  if (tab === "code") return { user, code: user.then((found) => (includes(found, "developer") ? get(`processors/${encodeURIComponent(processor)}/code`) : null)) };
  const metrics = get("metrics", { refresh: "true", time_range: MINUTES[range], algorithm: processor });
  return { files: get("files", { processor, folder: station, limit: NEWEST }), processors: get("overview", { range }), facility: get("stations", { range }), setup: get("setup"), user, ...(station && { compared: get("comparison", { algorithm: processor, time_range: MINUTES[range] }) }), metrics, details: metrics.then((answer) => drawings(answer, MINUTES[range])) };
}

export function render(parts, params) {
  const { range, processor, station, tab, edit, add, file } = params;
  if (add) return adding();
  const ranges = rangeChoice(range, (value) => address("processors", { processor, station, range: value, file }));
  if (!processor) return list(parts, ranges, params);
  if (edit) return editing(parts.setup, parts.user, processor, edit, file);
  const views = [["", "Results"], ["settings", "Settings"], ...(includes(parts.user, "developer") || tab === "code" ? [["code", "Code"]] : [])];
  const own = parts.facility?.data?.stations.filter((one) => one.processor === processor) ?? [];
  const here = own.find(({ key }) => key === station);
  const name = station ? words(here?.name ?? station) : words(processor);
  const parent = station ? h("a", { href: address("overview", { range }) }, "Overview") : link("processors", {}, "Processors");
  const head = heading(name, !tab && ranges, parent, tabs("Parts of the processor", views, tab ?? "", (value) => address("processors", { processor, station, tab: value, file })), station ? where(here, processor) : about(parts.setup, processor));
  if (tab === "settings") return [head, configuration(parts.setup, parts.user, processor, file)];
  if (tab === "code") return [head, source(parts.code, parts.user)];
  return [
    head,
    station && parts.facility?.ok && wrong(parts.facility.data, station),
    newest(parts.files, params),
    station ? filesOfStation(here, parts.facility) : null,
    station ? measuredHere(parts.compared, station, range) : measured(parts.metrics, parts.details, processor, range),
    !station && own.length > 1 && parts.facility.data.available && block("Stations", stationTable(own, params, MINUTES[range] * 60)),
    !station && history(parts.processors, processor),
  ];
}

/** Files of one processor per step. Not being listed means it had none, provided the numbers could be read at all. */
function filesOf(name, { series, streams, failures, step }) {
  const none = (field) => series.map((point) => (point[field] === null ? null : 0));
  return filesPerStep(streams[name] ?? none("completed"), failures[name] ?? none("failed"), step);
}

function list({ processors: result, newest: latest, stored, metrics, details }, ranges, params) {
  const head = heading("Processors", [ranges, h("a", { class: "button wide", href: address("processors", { add: "1" }) }, "Add a processor")]);
  if (!result) return [head, loading()];
  if (!result.ok) return [head, notice(failure(result, "The processors are"))];
  const { data } = result;
  if (!data.processors.length) return [head, empty("No processor is configured yet.")];
  const partly = data.available && ([data.completed, data.failed].includes(null) || data.series.some((point) => point.completed !== null && point.failed === null));
  return [head, !data.available && notice(MISSING[data.reason]), partly && notice("Some figures could not be read from Prometheus."), lanes(data, { newest: latest, stored }, { metrics, details }, params)];
}

/** Where a station is, and what looks at its files. */
const where = (here, processor) => [here?.group && `${words(here.group)}, `, processorLink(processor), here && [" ", h("code", null, here.path)]];

/** What is wrong with this station, in the words of the overview. */
function wrong({ attention }, station) {
  const one = attention.find(({ stations }) => stations.includes(station));
  if (!one) return null;
  const [, what, more] = said(one);
  return h("p", { class: "wrong-here" }, h("span", { class: "danger" }, what, one.since && ` since ${clock(one.since)}`), more && h("span", { class: "muted" }, more));
}

function filesOfStation(here, facility) {
  if (!facility) return block("Files", loading());
  if (!facility.ok || !here) return null;
  const { times, step } = facility.data;
  return block(
    "Files",
    figures([
      ["Files", count(here.files)],
      ["Failed", count(here.failures), here.failures > 0 && "danger"],
      ["Success rate", percent(here.files ? 1 - here.failures / here.files : null)],
    ]),
    times.length > 0 && perStep(times, step, here.completed, here.failed),
  );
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
  return [known[0].description, " ", folders.length ? [folders.length > MOST_FOLDERS ? plural(folders.length, "folder") : folders.map(({ path }, i) => [i > 0 && ", ", h("code", null, path)]), `, version ${folders[0].version}`] : "No folder uses it."];
}

/** How many files came, how they ended, and when. */
function history(result, name) {
  if (!result) return block("Files", loading());
  if (!result.ok) return block("Files", notice(failure(result, "The figures are")));
  const { data } = result;
  const row = data.processors.find((candidate) => candidate.name === name) ?? {};
  return block(
    "Files",
    !data.available && notice(MISSING[data.reason]),
    figures([
      ["Files", count(worked(row))],
      ["Failed", count(row.failed), row.failed > 0 && "danger"],
      ["Success rate", percent(row.success_rate)],
      ["Time per file", duration(row.duration_ms)],
    ]),
    data.series.length > 0 && course(data, name),
  );
}

function course(data, name) {
  const steps = filesOf(name, data);
  return perStep(data.series.map((point) => point.time), data.step, steps.map((one) => one?.completed ?? null), steps.map((one) => one?.failed ?? null));
}

const perStep = (times, step, completed, failed) =>
  columns({
    label: step === 60 ? "Files per minute" : `Files per ${step / 60} minutes`,
    x: times,
    xName: "Time",
    series: [{ name: "completed", values: completed }, ...(failed.some((value) => value !== null) ? [{ name: "failed", look: "failed", values: failed }] : [])],
    formatX: clock,
  });

/** The newest files as pictures. One that failed says so. */
function newest(result, params) {
  const title = ["Newest files", h("a", { class: "button", href: address("files", { processor: params.processor, station: params.station }) }, "All files")];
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
          fileLink(file, address("processors", { ...params, file: file.task_id }), file.task_id === params.file, preview(file, "newest", "(max-width: 48rem) 72vw, 14rem"), h("span", { class: "key" }, breakable(nameOf(file))), h("span", { class: file.error ? "danger" : "muted" }, file.error ? "Failed " : null, when(file.at))),
        ),
      ),
    ),
  );
}

/** What this station measured, and how far that is from the other stations with the same processor. */
function measuredHere(result, station, range) {
  if (!result) return block("Measurements", loading());
  if (!result.ok) return block("Measurements", notice(failure(result, "The measurements are")));
  const own = result.data.groups.flatMap((group) => group.stations.filter((one) => one.station === station).map((one) => ({ group, one })));
  if (!own.length) return block("Measurements", h("p", { class: "muted" }, result.data.groups.some((group) => group.without_station) ? "These values were stored before stations were recorded." : "Nothing was measured in this period."));
  return block("Measurements", h("div", { class: "panels" }, own.map(({ group, one }) => stationPanel(group, one, range))));
}

function measured(result, details, name, range) {
  if (!result) return block("Measurements", loading());
  if (!result.ok) return block("Measurements", notice(failure(result, "The measurements are")));
  const rows = result.data.metrics.filter((metric) => metric.processor_name === name);
  if (!rows.length) return block("Measurements", h("p", { class: "muted" }, "Nothing was measured in this period."));
  return block("Measurements", h("div", { class: "panels" }, rows.map((metric) => panel(metric, range, details?.[keyOf(metric)], false))));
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

const settled = ({ key, path, file, version, processor, settings, endings }, root, user, open) =>
  part(
    path,
    [
      h("dl", { class: "stack" }, fact("Settings file", h("code", null, `${root}/${file}`)), fact("Version", version), fact("Files", endings.includes("*") ? "All" : endings.join(", "))),
      settings.length > 0 && editLink(user, address("processors", { processor, tab: "settings", edit: key, file: open })),
    ],
    settings.length ? settingsTable(`Settings for ${path}`, settings) : h("p", { class: "muted" }, "This processor has no settings."),
  );

const fact = (name, ...content) => h("div", null, h("dt", { class: "muted" }, name), h("dd", null, content));

/** The form for the settings of one folder. Two folders can share a file, and then both change. */
function editing(setup, user, name, key, open) {
  const back = address("processors", { processor: name, tab: "settings", file: open });
  const head = heading("Edit settings", null, h("a", { href: back }, words(name)));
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
