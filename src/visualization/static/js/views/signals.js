/** Everything that is measured, from a metric over the places where it is measured to a single one. */

import { failure, get } from "../api.js";
import { folderRow, rowsHead, signalRow } from "../board.js";
import { curve } from "../curve.js";
import { h } from "../dom.js";
import { fileLink, nameOf, preview } from "../file.js";
import { clock, count, percent, since, words } from "../format.js";
import { UNREAD, breakable, empty, heading, loading, notice, processorLink, tabs, when } from "../parts.js";
import { ALL, MINUTES, RANGES, rangeChoice } from "../range.js";
import { address } from "../router.js";
import { figure, fits, isWrong, placeOf, range as rangeOf, to, together, wrongFirst } from "../signals.js";
import { timeline } from "../timeline.js";
import { row as signalOf } from "./control.js";
import { valuesOf } from "./values.js";

const NEWEST = 7;
const MANY = 24; // more folders are shown by their groups first
const MOST_ROWS = 200;
const EVERY = [...RANGES, [ALL, "All"]];

/** What is typed is looked for in the answers there are. */
export const local = ["text", "all"];

export const title = ({ metric, group, folder }) => (folder ? words(folder) : metric ? words(metric) : group ? words(group) : "Signals");

export function load({ range, metric, processor, version: chosen, group, folder, tab }) {
  if (tab === "values" && metric) {
    const minutes = MINUTES[range]; // none for all
    const signals = get("signals", { range: range === ALL ? "24h" : range });
    const version = (answer) => answer.data?.signals.find((one) => one.metric === metric && one.processor === processor)?.version;
    return {
      signals,
      metric: signals.then((answer) => get(`metrics/${encodeURIComponent(metric)}/data`, { algorithm: processor, version: chosen ?? version(answer), time_range: minutes })),
      compared: get("comparison", { metric, time_range: minutes }),
    };
  }
  const signals = get("signals", { range });
  if (folder) return { signals, values: get("signals/values", { range, folder }), files: get("files", { folder, limit: NEWEST }) };
  return { signals, ...((metric || group) && { values: get("signals/values", { range, metric, processor, group }) }) };
}

export function render(parts, params) {
  const { signals: answer } = parts;
  if (!answer) return [heading(title(params)), loading()];
  if (!answer.ok) return [heading(title(params)), notice(failure(answer, "The signals are"))];
  const { folders: all } = answer.data;
  const folders = new Map(all.map((folder) => [folder.key, folder]));
  if (params.folder) return single(parts, params, folders);
  if (params.metric || params.group) return level(parts, params, folders);
  return everything(answer.data, params, folders);
}

/** The field stays the same element while the page is drawn again, so that typing goes on. */
const field = h("input", { id: "signals-text", class: "filter", type: "search", placeholder: "Filter", "aria-label": "Filter", autocomplete: "off", spellcheck: "false" });
let changeText = () => {};
field.addEventListener("input", () => changeText(field.value));

function filter(params) {
  const text = params.text ?? "";
  if (field.value.trim() !== text) field.value = text;
  changeText = (value) => {
    history.replaceState(null, "", address("signals", { ...params, text: value.trim(), all: null }));
    dispatchEvent(new HashChangeEvent("hashchange"));
  };
  return field;
}

/** The way from all signals to this one. On a phone only the last step is shown, as the way back. */
const crumbs = (...steps) => h("span", { class: "crumbs" }, steps.map(([name, href]) => h("a", { href }, name)));

const controls = (params, options) => [filter(params), rangeChoice(params.range, (range) => address("signals", { ...params, range }), options)];

/** All metrics, and with a text also the single places that fit it. */
function everything({ signals, attention, times, complete }, params, folders) {
  const { text } = params;
  const head = heading("Signals", controls(params));
  if (!signals.length) return [head, complete ? empty("Nothing was measured yet.") : notice(UNREAD)];
  const shown = wrongFirst(signals.filter(({ metric, processor }) => fits(text, metric, processor)), ({ wrong }) => wrong > 0);
  const places = text ? [...folders.values()].filter((one) => fits(text, one.name, one.group, one.processor, one.key)) : [];
  if (!shown.length && !places.length) return [head, empty("Nothing has this name.")];
  return [
    head,
    shown.length > 0 && h("section", { class: "signal-rows", "aria-label": "Signals" }, rowsHead(times, "Usually"), shown.map((signal) => signalOf(signal, signals, attention, folders, times))),
    places.length > 0 &&
      h(
        "section",
        { class: "places", "aria-label": "Places" },
        wrongFirst(places, isWrong).slice(0, MOST_ROWS).map((one) => h("a", { href: to({ folder: one.key }) }, h("strong", null, placeOf(one)), h("span", { class: "muted" }, words(one.processor)), h("span", { class: `num ${isWrong(one) ? "hot" : "muted"}` }, isWrong(one) ? STATES[one.state] : one.last ? when(moment(one.last)) : "–"))),
      ),
  ];
}

const STATES = { failing: "Failing", silent: "No files", unreachable: "No connection", drifting: "Unusual" };
const moment = (time) => (typeof time === "number" ? new Date(time * 1000).toISOString() : time);

/** One metric in its folders, or the folders of one group. Many are shown by their groups first. */
function level(parts, params, folders) {
  const { metric, processor, version, group, tab, text } = params;
  const own = parts.signals.data.signals.find((one) => one.metric === metric && (!processor || one.processor === processor) && (!version || one.version === version));
  const views = metric && !group && [["", "Course"], ["values", "Values"]];
  const parent = crumbs(["Signals", to({})], ...(metric && group ? [[words(metric), to({ metric, processor })]] : []));
  const about = metric ? [own && processorLink(own.processor), own?.usual && `, usually ${rangeOf(own.usual, own)}${own.unit ? ` ${own.unit}` : ""}`] : null;
  const name = metric && group ? `${words(metric)}, ${words(group)}` : words(metric ?? group);
  const head = heading(name, tab === "values" ? controls(params, EVERY).slice(1) : controls(params), parent, views && tabs("Parts of the signal", views, tab ?? "", (value) => address("signals", { ...params, tab: value })), about);
  if (tab === "values") return [head, valuesOf(parts, params, folders)];
  if (!parts.values) return [head, loading()];
  if (!parts.values.ok) return [head, notice(failure(parts.values, "The values are"))];
  const { rows: all, times, complete } = parts.values.data;
  const found = version ? all.filter((row) => row.version === version) : all;
  const rows = found.filter((row) => folders.has(row.folder)).filter((row) => fits(text, folders.get(row.folder).name, folders.get(row.folder).group, row.metric, row.folder));
  if (!rows.length) return [head, text ? empty("Nothing has this name.") : unmeasured(complete)];
  const groups = new Set(found.map((row) => folders.get(row.folder)?.group));
  if (metric && !group && !text && found.length > MANY && groups.size > 1) return [head, byGroup(rows, times, params, folders)];
  const isMixed = !metric;
  const sorted = wrongFirst(rows, (row) => isWrong(folders.get(row.folder)) && row.since);
  const most = params.all ? sorted.length : MOST_ROWS;
  return [
    head,
    h(
      "section",
      { class: "signal-rows", "aria-label": name },
      rowsHead(times, "Last file"),
      sorted.slice(0, most).map((row) => {
        const folder = folders.get(row.folder);
        return folderRow(row, folder, times, { href: to({ metric: row.metric, folder: row.folder }), more: isMixed ? words(row.metric) : !group && folder.group ? words(folder.group) : null });
      }),
    ),
    sorted.length > most && h("p", { class: "more-signals" }, h("a", { href: address("signals", { ...params, all: "1" }) }, `${count(sorted.length - most)} more`)),
  ];
}

const unmeasured = (complete) => (complete ? empty("Nothing was measured here yet.") : notice(UNREAD));

function byGroup(rows, times, { metric, processor, version }, folders) {
  const groups = Map.groupBy(rows, (row) => folders.get(row.folder).group ?? row.folder);
  const joined = [...groups].map(([group, own]) => {
    const wrong = own.filter((row) => row.since && isWrong(folders.get(row.folder)));
    return { ...own[0], ...together(own), group, folder: folders.get(own[0].folder).group ? null : own[0].folder, wrong: wrong.length, folders: own.length, isSilent: wrong.length === own.length && wrong.every((row) => folders.get(row.folder).state === "silent") };
  });
  return h(
    "section",
    { class: "signal-rows", "aria-label": words(metric) },
    rowsHead(times, "Usually"),
    wrongFirst(joined, ({ wrong }) => wrong > 0).map((one) => signalRow(one, times, { href: one.folder ? to({ metric, folder: one.folder }) : to({ metric, processor, version, group: one.group }), name: words(one.group), more: count(one.folders) })),
  );
}

/** One metric in one folder: its value, its course, the newest file, and where that comes from. */
function single(parts, params, folders) {
  const folder = folders.get(params.folder);
  if (!folder) return [heading("Signals", null, crumbs(["Signals", to({})])), empty("This folder is not watched any more.")];
  const rows = parts.values?.data?.rows ?? [];
  const row = rows.find(({ metric }) => metric === params.metric) ?? rows.find((one) => one.is_leading) ?? rows[0];
  const alike = [...folders.values()].filter(({ processor }) => processor === folder.processor);
  const metric = row?.metric ?? params.metric;
  const name = metric ? (alike.length > 1 ? `${words(metric)}, ${words(folder.name)}` : words(metric)) : words(folder.name);
  const parent = crumbs(
    ["Signals", to({})],
    ...(metric && alike.length > 1 ? [[words(metric), to({ metric, processor: folder.processor })]] : []),
    ...(folder.group && alike.length > 1 ? [[words(folder.group), alike.length > MANY && metric ? to({ metric, processor: folder.processor, group: folder.group }) : to({ group: folder.group })]] : []),
  );
  const views = rows.length > 1 && tabs("Metrics", rows.map((one) => [one.metric, words(one.metric)]), metric, (value) => to({ metric: value, folder: folder.key, range: params.range }));
  const cause = parts.signals.data.attention.find((one) => one.folders.includes(folder.key) && (one.kind !== "drifting" || one.metric === metric));
  const head = heading(name, [steps(alike, folder, params), rangeChoice(params.range, (range) => address("signals", { ...params, range }))], parent, views);
  if (!parts.values) return [head, loading()];
  if (!parts.values.ok) return [head, notice(failure(parts.values, "The values are"))];
  return [
    head,
    h(
      "div",
      { class: "single" },
      reading(row, cause, folder),
      row ? course(row, parts.values.data.times, folder, name) : unmeasured(parts.values.data.complete),
      h("div", { class: "single-files" }, newestFile(parts.files, cause), fileList(parts.files, params, folder)),
    ),
  ];
}

/** The folders with the same processor, one after the other, those with a problem first. */
function steps(alike, folder, { metric }) {
  if (alike.length < 2) return null;
  const sorted = wrongFirst(alike, isWrong);
  const at = sorted.indexOf(folder);
  const step = (by, label, sign) => h("a", { class: "tool", href: to({ metric, folder: sorted[(at + by + sorted.length) % sorted.length].key }), "aria-label": label, title: label }, sign);
  return h("span", { class: "steps" }, step(-1, "Previous", "\u2039"), step(1, "Next", "\u203a"));
}

function reading(row, cause, folder) {
  const pair = (text, of, isHot) => h("span", { class: "pair" }, h("span", { class: isHot && "hot" }, text), of && h("span", { class: "muted" }, ` ${of}`));
  return h(
    "p",
    { class: "single-figure" },
    row && pair(figure(row.value, row), row.usual && `usually ${rangeOf(row.usual, row)}`, cause?.kind === "drifting"),
    cause?.kind === "failing" && pair(percent(cause.failed / cause.files), "files failed", true),
    cause?.kind === "silent" && pair(since(folder.since), "since the last file", true),
    cause?.kind === "unreachable" && pair("No connection", null, true),
  );
}

function course(row, times, folder, label) {
  const now = h("span", { class: "single-reading", "aria-live": "off" });
  const read = (i) => now.replaceChildren(...(i === null ? [] : [h("span", { class: "muted" }, clock(times[i])), ` ${figure(row.values[i], row)}`]));
  return h("div", { class: "single-course" }, now, curve({ ...row, isSilent: ["silent", "unreachable"].includes(folder.state) }, times, { label, onread: read }), h("div", { class: "muted" }, timeline(times)));
}

function newestFile(answer, cause) {
  if (!answer) return loading();
  const files = answer.data?.files ?? [];
  const file = (cause?.kind === "failing" && files.find(({ state }) => state === "failed")) || files.find(({ state }) => ["done", "failed"].includes(state));
  if (!file) return h("p", { class: "muted" }, answer.ok ? "No files yet." : failure(answer, "The files are"));
  return h("div", null, h("p", { class: file.error ? "hot single-why" : "muted single-why" }, file.error ?? "Newest file"), preview(file, "sight", "(max-width: 48rem) 100vw, 40rem"));
}

function fileList(answer, params, folder) {
  const files = answer?.data?.files ?? [];
  return h(
    "div",
    null,
    h("ul", { class: "short-files" }, files.map((file) => h("li", null, fileLink(file, address("signals", { ...params, file: file.task_id }), file.task_id === params.file, h("span", { class: "key" }, breakable(nameOf(file))), h("span", { class: file.error ? "hot" : "muted" }, file.error ? "Failed" : null), h("span", { class: "muted num" }, when(file.at)))))),
    files.length >= NEWEST && h("p", { class: "all-files" }, h("a", { href: address("files", { folder: folder.key }) }, "All files")),
    h("p", { class: "origin muted" }, h("span", { class: "mono" }, breakable(folder.path)), " \u2192 ", processorLink(folder.processor)),
  );
}
