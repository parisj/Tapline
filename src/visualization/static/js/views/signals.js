/** Everything that is measured: all signals, one of them with its places, and one of its places. */

import { failure, get } from "../api.js";
import { signalRow } from "../calm.js";
import { previewOf } from "../drawing.js";
import { h } from "../dom.js";
import { UNKNOWN, count, words } from "../format.js";
import { UNREAD, empty, heading, loading, notice, tabs, when } from "../parts.js";
import { ALL, MINUTES, RANGES, rangeChoice } from "../range.js";
import { address } from "../router.js";
import { concerns, fits, hrefOf, inOrder, isPlaceOf, isTwice, isWrong, latest, placeOf, said, to, whereOf, wrongFirst } from "../signals.js";
import { signalPage } from "../signalpage.js";
import { valuesOf } from "./values.js";

const MOST_ROWS = 200;
const TILES = 12; // more signals are a list
const EVERY = [...RANGES, [ALL, "All"]];

/** What is typed is looked for in the answers there are. */
export const local = ["text", "all"];

export const title = ({ metric, group, folder }) => (folder ? words(folder) : metric ? words(metric) : group ? words(group) : "Signals");

/** Which signal the address means: a folder alone stands for the metric that stands for it. */
function meant({ data }, { metric, processor, version, folder }) {
  const place = data?.folders.find(({ key }) => key === folder);
  const [owner, made] = [processor ?? place?.processor, version ?? place?.version];
  const all = (data?.signals ?? []).filter((one) => !owner || one.processor === owner);
  const own = all.filter((one) => one.version === made);
  const from = own.length ? own : all;
  return from.find((one) => one.metric === metric) ?? (metric ? undefined : (from.find((one) => one.is_leading) ?? from[0]));
}

/** What is wrong with a signal, or with one of its places. */
const causeOf = ({ attention }, signal, folder) => signal && inOrder(attention).find((cause) => concerns(cause, signal) && (!folder || cause.folders.includes(folder)));

export function load(params) {
  const { range, metric, processor, version, group, folder, tab, list } = params;
  const signals = get("signals", { range: range === ALL ? "24h" : range });
  if (tab === "values" && metric) {
    const minutes = MINUTES[range]; // none for all
    return {
      signals,
      metric: signals.then((answer) => get(`metrics/${encodeURIComponent(metric)}/data`, { algorithm: processor, version: version ?? meant(answer, params)?.version, time_range: minutes })),
      compared: get("comparison", { metric, time_range: minutes }),
    };
  }
  if (group && !metric) return { signals, values: get("signals/values", { range, group }) };
  if (!metric && !folder) return { signals };
  const values = signals.then((answer) => {
    const signal = meant(answer, params);
    return signal ? get("signals/values", { range, metric: signal.metric, processor: signal.processor }) : { ok: answer.ok, status: answer.status, data: { rows: [], times: [], complete: answer.data?.complete } };
  });
  return { signals, values, ...(folder && { beside: get("signals/values", { range, folder }) }), ...(!list && { evidence: signals.then((answer) => evidenceOf(answer, params)) }) };
}

/** The file to look at: the one that failed, otherwise the newest there is, with what can be drawn of it. */
async function evidenceOf(answer, params) {
  if (!answer.ok) return null;
  const signal = meant(answer, params);
  const cause = causeOf(answer.data, signal, params.folder);
  const isFailing = cause?.kind === "failing";
  const own = new Set(cause && signal ? answer.data.folders.filter((one) => cause.folders.includes(one.key) && isPlaceOf(signal, one)).map(({ key }) => key) : []);
  if (isFailing && cause.file && own.has(cause.file.folder) && (!params.folder || cause.file.folder === params.folder)) return shownOf(cause.file);
  const folder = params.folder ?? [...own][0];
  const found = await get("files", { folder, processor: folder ? null : signal?.processor, state: isFailing ? "failed" : null, limit: 20 });
  if (!found.ok) return { file: null, preview: null, problem: failure(found, "The files are") };
  return shownOf(found.data.files.find(({ state }) => ["done", "failed"].includes(state)));
}

const shownOf = async (file) => ({ file: file ?? null, preview: file ? (await previewOf(file)).data : null });

export function render(parts, params) {
  const { signals: answer } = parts;
  if (!answer) return [heading(title(params)), loading()];
  if (!answer.ok) return [heading(title(params)), notice(failure(answer, "The signals are"))];
  const folders = new Map(answer.data.folders.map((folder) => [folder.key, folder]));
  if (params.group && !params.metric) return groupPage(parts, params, folders);
  if (params.metric || params.folder) return oneSignal(parts, params, folders);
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
const ranges = (params, options) => rangeChoice(params.range, (range) => address("signals", { ...params, range }), options);

/** All signals, those with a problem first, and with a text also the single places that fit it. */
function everything({ signals, attention, times, complete }, params, folders) {
  const { text } = params;
  const head = heading("Signals", [filter(params), ranges(params)]);
  if (!signals.length) return [head, complete ? empty("Nothing was measured yet.") : notice(UNREAD)];
  const shown = wrongFirst(signals.filter(({ metric, processor }) => fits(text, metric, processor)), ({ wrong }) => wrong > 0);
  const found = text ? wrongFirst([...folders.values()].filter((one) => fits(text, one.name, one.group, one.processor, one.key)), isWrong) : [];
  if (!shown.length && !found.length) return [head, empty("Nothing has this name.")];
  const row = (signal) => {
    const twice = isTwice(signal, signals);
    const causes = inOrder(attention).filter((cause) => concerns(cause, signal));
    const drift = causes.find(({ kind }) => kind === "drifting");
    const other = !drift && signal.wrong > 0 && causes[0];
    const own = drift ? { ...signal, values: drift.values, usual: drift.usual, value: drift.value, since: drift.since } : { ...signal, since: null };
    return h("li", null, signalRow(own, times, { href: hrefOf(signal, signals), name: twice ? `${words(signal.metric)} ${signal.version}` : words(signal.metric), more: (drift ?? other) && whereOf(drift ?? other, folders, signal), trouble: other && troubleOf(other, times.at(-1)) }));
  };
  return [
    head,
    shown.length > 0 && h("ul", { class: `signals ${shown.length <= TILES && !text ? "is-tiled" : ""}`, "aria-label": "Signals" }, shown.map(row)),
    found.length > 0 && h("section", { class: "found-places", "aria-label": "Places" }, found.slice(0, MOST_ROWS).map((one) => h("a", { href: to({ folder: one.key }) }, h("strong", null, placeOf(one)), h("span", { class: "muted" }, words(one.processor)), h("span", { class: `num ${isWrong(one) ? "hot" : "muted"}` }, isWrong(one) ? STATES[one.state] : one.last ? when(moment(one.last)) : UNKNOWN)))),
  ];
}

function troubleOf(cause, now) {
  const { number, unit } = said(cause, now);
  // How many of the files fail is known for all processors together. This is only one of them.
  if (cause.kind === "failing" && new Set(cause.signals.map(({ processor }) => processor)).size > 1) return "files fail";
  return { failing: `${number} ${unit} fail`, silent: `no file for ${number} ${unit}` }[cause.kind] ?? "no connection";
}

const STATES = { failing: "Files fail", silent: "No file", unreachable: "No connection", drifting: "Unusual" };
const moment = (time) => (typeof time === "number" ? new Date(time * 1000).toISOString() : time);
const unmeasured = (complete) => (complete ? empty("Nothing was measured here yet.") : notice(UNREAD));

/** A value that is strange concerns only this one metric of a place, and a file that is missing all of them. */
const isTrouble = (folder, metric) => isWrong(folder) && (folder.state !== "drifting" || folder.metric === metric);

/** Many places as rows, whatever is measured there. */
function placeRows(rows, times, folders, params, isMixed) {
  const { text } = params;
  const fitting = rows.filter((row) => folders.has(row.folder) && fits(text, folders.get(row.folder).name, folders.get(row.folder).group, row.metric, row.folder));
  const sorted = wrongFirst(fitting, (row) => isTrouble(folders.get(row.folder), row.metric));
  if (!sorted.length) return empty("Nothing has this name.");
  const most = params.all ? sorted.length : MOST_ROWS;
  return [
    h(
      "ul",
      { class: "signals", "aria-label": "Places" },
      sorted.slice(0, most).map((row) => {
        const folder = folders.get(row.folder);
        const state = isTrouble(folder, row.metric) ? STATES[folder.state] : null;
        return h("li", null, signalRow({ ...row, since: folder.state === "drifting" && state ? folder.since : null }, times, { href: to({ metric: row.metric, folder: row.folder }), name: isMixed ? `${words(folder.name)}, ${words(row.metric)}` : placeOf(folder), trouble: folder.state !== "drifting" && state }));
      }),
    ),
    sorted.length > most && h("p", { class: "more" }, h("a", { class: "button", href: address("signals", { ...params, all: "1" }) }, `${count(sorted.length - most)} more`)),
  ];
}

function groupPage(parts, params, folders) {
  const head = heading(words(params.group), [filter(params), ranges(params)], crumbs(["Signals", to({})]));
  if (!parts.values) return [head, loading()];
  if (!parts.values.ok) return [head, notice(failure(parts.values, "The values are"))];
  const { rows, times, complete } = parts.values.data;
  return [head, rows.length ? placeRows(rows, times, folders, params, true) : unmeasured(complete)];
}

/** One signal in all its places, or in one of them. */
function oneSignal(parts, params, folders) {
  const { data } = parts.signals;
  const signal = meant(parts.signals, params);
  const folder = params.folder && folders.get(params.folder);
  if (params.folder && !folder) return [heading("Signals", null, crumbs(["Signals", to({})])), empty("This folder is not watched any more.")];
  const name = words(signal?.metric ?? params.metric ?? params.folder);
  const views = !params.folder && [["", "Course"], ["values", "Values"]];
  const back = params.folder && signal ? crumbs(["Signals", to({})], [words(signal.metric), to({ metric: signal.metric, processor: signal.processor, version: params.version })]) : crumbs(["Signals", to({})]);
  const head = (controls, more) => heading(name, controls, back, views && tabs("Parts of the signal", views, params.tab ?? "", (value) => address("signals", { ...params, tab: value })), more);
  if (params.tab === "values") return [head(ranges(params, EVERY)), valuesOf(parts, params, folders)];
  if (!parts.values) return [head(ranges(params)), loading()];
  if (!parts.values.ok) return [head(ranges(params)), notice(failure(parts.values, "The values are"))];
  const { times, complete } = parts.values.data;
  const cause = causeOf(data, signal, params.folder);
  const rows = parts.values.data.rows.filter((row) => folders.has(row.folder) && row.version === signal?.version).map((row) => ({ ...row, value: latest(row.values), isWrong: isTrouble(folders.get(row.folder), row.metric) }));
  // What the cause does to this signal in its own places, or in the one the page is about.
  const affected = (params.folder ? parts.beside?.data?.affected : parts.values.data.affected) ?? [];
  const own = cause && affected.find((one) => one.metric === signal.metric && one.version === signal.version && one.kind === cause.kind && one.folders.some((key) => cause.folders.includes(key)));
  if (!signal || !rows.length) return [head(ranges(params)), folder && h("p", { class: "origin muted" }, h("span", { class: "mono" }, folder.path)), unmeasured(complete)];
  if (params.list) return [head([filter(params), ranges(params)]), placeRows(rows, times, folders, params, false)];

  const tools = [ranges(params), h("a", { class: "quiet-link", href: address("signals", { metric: signal.metric, processor: signal.processor, version: params.version, tab: "values" }) }, "Values")];
  return [signalPage({ signal, rows, folders, times, cause: cause && { ...cause, ...own }, params, back, tools, signals: data.signals, evidence: parts.evidence, beside: parts.beside?.data?.rows })];
}
