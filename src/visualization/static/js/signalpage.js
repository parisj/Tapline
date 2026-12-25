/** The page of one signal: how much, since when, its course, and below that the places, the file and what changed. */

import { h } from "./dom.js";
import { fileOf } from "./evidence.js";
import { fileLink, nameOf } from "./file.js";
import { UNKNOWN, clock, count, plural, words } from "./format.js";
import { breakable, loading, processorLink, when } from "./parts.js";
import { othersOf, places } from "./places.js";
import { address } from "./router.js";
import { bare, compared, full, latest, placeOf, said, to, unitOf, whereOf, wrongFirst } from "./signals.js";
import { courseChart, failuresChart, subject } from "./subject.js";

/** rows: every place, with its value now and whether something is wrong there. cause: of the trouble, if there is one. */
export function signalPage({ signal, rows, folders, times, cause, params, back, tools, signals, evidence, beside }) {
  const row = rows.find((one) => one.folder === params.folder);
  const focus = row ?? (cause && cause.metric === signal.metric ? cause : rows.length === 1 ? rows[0] : signal);
  const inFocus = row ? [row.folder] : cause ? cause.folders : [];
  const well = rows.filter((one) => !one.isWrong && !inFocus.includes(one.folder));
  const shown = { values: focus.values, usual: focus.usual, kind: signal.kind, unit: signal.unit, name: signal.name };
  const begin = row && cause ? folders.get(row.folder).since : cause?.since;
  const options = { signal: shown, times, isOne: Boolean(row), cause: cause?.kind === "unreachable" ? "silent" : cause?.kind, begin, others: rows.length > 1 ? othersOf(well) : null, isLarge: true };
  const top = described({ signal, shown, cause, row, rows, begin, times, folders });
  const isFailing = cause?.kind === "failing" && cause.failures;
  const charts = [...(isFailing ? [{ ...failuresChart(cause, row && cause.folders.length > 1 ? { title: `Failed files in 6 min, ${cause.folders.length} places together` } : {}), look: "is-failures" }] : []), courseChart(options)];
  const about = subject({ ...top, charts, isPage: true, look: `is-page ${isFailing ? "has-two" : ""}`, isIrregular: Boolean(cause) && top.isIrregular });
  const course = about.plots.at(-1);
  const onpoint = (one) => course.redraw(drawnWith(options, one && !inFocus.includes(one.folder) ? one : null, folders));
  const all = { metric: signal.metric, processor: signal.processor, version: params.version };
  return h(
    "div",
    { class: "signal-page" },
    h("div", { class: "signal-head" }, h("p", { class: "parent" }, back), h("div", { class: "signal-tools" }, row && steps(rows, row, signal, folders), tools)),
    about,
    h(
      "div",
      { class: "deeper" },
      places(rows, folders, signal, { chosen: params.folder, onpoint, allHref: address("signals", { ...all, list: "1" }) }),
      fileBox(evidence, params, folders, cause),
      changes({ signal, shown, cause, row, rows, begin, times, folders, signals, beside }),
    ),
  );
}

const drawnWith = (options, one, folders) => courseChart({ ...options, highlight: one?.values, highlightName: one ? words(folders.get(one.folder).name) : undefined }).draw;

/** The head of the page: the same words as on the control center, or the plain value where all is well. */
function described({ signal, shown, cause, row, rows, begin, times, folders }) {
  const value = latest(shown.values);
  const title = words(signal.metric);
  const where = row ? placeOf(folders.get(row.folder)) : cause ? whereOf(cause, folders) : plural(rows.length, "place");
  const plain = { title, where, number: bare(value, shown), unit: unitOf(shown), isIrregular: false };
  if (!cause) {
    if (value === null) return plain;
    const known = shown.values.map((one, i) => [one, times[i]]).filter(([one]) => one !== null);
    const [low, high] = [known.reduce((a, b) => (b[0] < a[0] ? b : a)), known.reduce((a, b) => (b[0] > a[0] ? b : a))];
    return { ...plain, statement: shown.usual ? "as usual" : "", facts: low[0] === high[0] ? [["Unchanged", "in this period"]] : [[`Lowest, ${clock(low[1])}`, full(low[0], shown)], [`Highest, ${clock(high[1])}`, full(high[0], shown)]] };
  }
  if (row && cause.kind === "failing" && cause.folders.length > 1) return { ...plain, statement: h("span", { class: "hot" }, `files fail since ${clock(begin)}`), facts: [["Together", `${count(cause.failed)} of ${plural(cause.files, "file")}`]] };
  const own = row ? { ...cause, folders: [row.folder], since: begin, values: shown.values, usual: shown.usual, ...(cause.folders.length > 1 && { missing: null }) } : cause;
  return { ...plain, ...said(own, times.at(-1)), facts: compared({ ...own, kind_of_value: signal.kind, unit: signal.unit }).filter(([, text]) => !text.startsWith(UNKNOWN)), isIrregular: true };
}

/** The places with the same processor, one after the other, those with a problem first. */
function steps(rows, here, signal, folders) {
  if (rows.length < 2) return null;
  const sorted = wrongFirst(rows, (row) => row.isWrong);
  const at = sorted.findIndex((row) => row === here);
  const step = (by, label, sign) => h("a", { class: "tool", href: to({ metric: signal.metric, folder: sorted[(at + by + sorted.length) % sorted.length].folder }), "aria-label": label, title: placeOf(folders.get(sorted[(at + by + sorted.length) % sorted.length].folder)) }, sign);
  return h("span", { class: "steps" }, step(-1, "Previous", "\u2039"), step(1, "Next", "\u203a"));
}

function fileBox(found, params, folders, cause) {
  const box = (...content) => h("section", { class: "file-of", "aria-label": "File" }, content);
  if (found === undefined) return box(loading());
  if (!found?.file) return box(h("h3", null, "File"), h("p", { class: "quiet" }, "No file yet."));
  const { file, preview } = found;
  const place = folders.get(file.folder);
  return box(
    h("h3", null, fileLink(file, address("signals", { ...params, file: file.task_id }), file.task_id === params.file, breakable(nameOf(file))), h("span", { class: "quiet" }, place && placeOf(place), ", ", when(file.at))),
    file.error && h("p", { class: "reason" }, file.error),
    h("div", { class: "file-content" }, fileOf(file, preview)),
    h("p", { class: "all-files" }, h("a", { href: params.folder ? address("files", { folder: params.folder }) : address("files", { processor: cause?.processor ?? file.processor_name }) }, "All files")),
  );
}

/** What changed, as far as the head does not say it already. */
function changes({ signal, shown, cause, row, rows, begin, times, folders, signals, beside }) {
  const list = [];
  const value = latest(shown.values);
  const at = shown.values.findLastIndex((one) => one !== null);
  const earlier = shown.values[Math.max(0, at - Math.round(1800 / (times[1] - times[0])))];
  if (cause && !row) {
    const groups = Map.groupBy(rows, (one) => folders.get(one.folder).group ?? "");
    for (const [group, own] of [...groups].filter(([name]) => name).slice(0, 4)) list.push([words(group), [h("b", { class: own.some((one) => one.isWrong) && "hot" }, count(own.filter((one) => one.isWrong).length)), ` of ${count(own.length)}`]]);
  }
  if (cause?.kind === "failing") list.push([words(signal.metric), `${full(value, shown)} in the files that could be read`]);
  if (cause?.kind === "silent") list.push(["Last value", full(value, shown)]);
  if (cause?.kind !== "silent" && value !== null && earlier !== null && earlier !== undefined) {
    const change = value - earlier;
    list.push(["Last 30 min", /[1-9]/.test(bare(change, shown)) ? `${change > 0 ? "+" : ""}${full(change, shown)}` : "no change"]);
  }
  if (shown.usual) list.push(["Usually", `${bare(shown.usual[0], shown)} to ${full(shown.usual[1], shown)}`]);
  const same = signals.filter((one) => one.processor === signal.processor && one.version === signal.version && one.metric !== signal.metric);
  for (const one of same.slice(0, 3)) {
    const here = row ? beside?.find((other) => other.metric === one.metric) : one;
    list.push([words(one.metric), h("a", { href: to({ metric: one.metric, ...(row ? { folder: row.folder } : { processor: one.processor }) }) }, here ? full(latest(here.values) ?? here.value, here) : UNKNOWN)]);
  }
  const folder = row ? folders.get(row.folder) : rows.length === 1 ? folders.get(rows[0].folder) : null;
  if (folder) list.push(["From", h("span", { class: "mono" }, breakable(folder.path))]);
  list.push(["Processor", processorLink(signal.processor)]);
  return h("section", { class: "changes", "aria-label": "Facts" }, h("h3", null, begin ? `Since ${clock(begin)}` : "Now"), h("dl", null, list.map(([name, text]) => h("div", null, h("dt", null, name), h("dd", null, text)))));
}
