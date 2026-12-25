/** The overview, one line per processor: the newest picture, what was measured in it, how that changed, and the files it came from. */

import { activity, ends, filesPerStep, highest } from "./activity.js";
import { h } from "./dom.js";
import { UNKNOWN, clock, count, percent, worked, words } from "./format.js";
import { fileLink, nameOf, preview } from "./file.js";
import { addressOf, isNumeric, keyOf, leading, newestOf, show, stepsOf } from "./measured.js";
import { breakable, processorLink, when } from "./parts.js";
import { address } from "./router.js";
import { ranked, shares, total } from "./shares.js";
import { trend } from "./trend.js";

const MOST_CATEGORIES = 3;

/**
 * latest: the newest file of every processor, from the history and from the storage
 * measured: all metrics, and the values of those that are no numbers. All of them are undefined while loading.
 */
export function lanes({ processors, series, streams, failures, step }, latest, measured, params) {
  const times = series.map((point) => point.time);
  const idle = series.map((point) => (point.completed === null ? null : 0));
  // A processor that is not listed had no failures, provided the failures could be read at all.
  const none = series.map((point) => (point.failed === null ? null : 0));
  const steps = processors.map(({ name }) => filesPerStep(streams[name] ?? idle, failures[name] ?? none, step));
  const first = urgent(processors);
  const time = { times, step, top: highest(steps) };
  return h(
    "section",
    { class: "lanes", "aria-label": "Processors" },
    h("ul", null, processors.map((processor, i) => lane(processor, steps[i], time, latest, measured, params, processor === first))),
    times.length > 0 && covered(times, step, time.top),
  );
}

/** The one that needs somebody most, otherwise the first. On a phone it is shown large, above the others. */
export const urgent = (processors) => processors.reduce((most, one) => ((one.failed ?? 0) > (most.failed ?? 0) ? one : most), processors[0]);

/** When the bars begin, what the highest one stands for, and when they end. On a phone it stands below the only bars there are. */
function covered(times, step, top) {
  const [from, to] = ends(times, step).map((text) => h("span", null, text));
  return h("p", { class: "period muted" }, from, h("span", null, `${step === 60 ? "Files per minute" : `Files per ${step / 60} minutes`}, highest ${count(top)}`), to);
}

/** A bar leads to the files it stands for. The figures beside it do the same for the keyboard. */
export const pick = (processor) => (since, until) => (location.hash = address("files", { processor, since, until }));

function lane(processor, files, { times, step, top }, latest, { metrics, details }, params, isFirst) {
  const { name } = processor;
  const file = newestFile(name, latest);
  const period = times.length ? [times[0] - step, times.at(-1)] : null;
  const metric = metrics?.ok && leading(metrics.data.metrics, name);
  const [value, course] = metric ? reading(metric, details?.[keyOf(metric)], period, params.range) : [h("div", { class: "reading muted" }, metrics ? UNKNOWN : ""), null];
  return h(
    "li",
    { class: isFirst ? "lane is-first" : "lane" },
    h("div", { class: "latest" }, picture(file, latest, params, isFirst)),
    h("div", { class: "who" }, h("h2", null, processorLink(name)), h("div", { class: "newest-file muted" }, file ? [h("span", { class: "key" }, breakable(nameOf(file))), h("span", { class: file.error && "danger" }, file.error ? "Failed " : null, when(file.at))] : null)),
    value,
    h("div", { class: "course" }, course, period && activity(files, { times, seconds: step, top, label: words(name), onpick: pick(name) }), period && isFirst && covered(times, step, top)),
    amounts(processor, period ? { since: period[0], until: period[1] } : {}),
  );
}

/** Returns the value that stands for the processor, and how it changed. */
function reading(metric, detail, period, range) {
  const { metric_name: name, processor_name: processor, min, max } = metric;
  const title = h("a", { href: addressOf(metric, range), title: name }, words(name));
  const said = (text, ...note) => h("div", { class: "reading" }, h("strong", null, text), h("span", { class: "of" }, title), note);
  if (!isNumeric(metric)) {
    const categories = detail?.data?.artifacts?.categories;
    if (!categories) return [said(UNKNOWN), null];
    const [[most, n]] = ranked(categories, 1);
    return [said(percent(n / total(categories)), h("span", { class: "muted" }, words(most))), shares(categories, MOST_CATEGORIES)];
  }
  const steps = stepsOf(metric);
  const text = show(metric);
  const newest = newestOf(steps);
  const note = h("span", { class: "muted" });
  const box = said(text(newest?.avg), note);
  // What is below the pointer is read where the value stands, so that nothing covers the drawing.
  const read = (step) => {
    box.firstChild.textContent = text((step ?? newest)?.avg);
    note.textContent = step ? clock(step.time) : `${text(min)} to ${text(max)}`;
  };
  read(null);
  if (!period || !newest) return [box, null];
  return [box, trend(steps, { period, label: `${words(name)} of ${words(processor)}`, onread: read, onpick: pick(processor) })];
}

function amounts(processor, period) {
  const { name, failed } = processor;
  const files = (which) => ({ href: address("files", { processor: name, ...which, ...period }) });
  const all = worked(processor);
  return h(
    "div",
    { class: "amounts" },
    h(all > 0 ? "a" : "span", all > 0 && files({}), h("strong", null, all === null ? UNKNOWN : count(all)), all === 1 ? " file" : " files"),
    failed > 0 ? h("a", { class: "danger", ...files({ state: "failed" }) }, `${count(failed)} failed`) : failed === null && h("span", { class: "muted" }, "failures unknown"), // None is not worth a word.
  );
}

const newestFile = (name, { newest, stored }) =>
  newest && stored && (newest.data?.files.find((one) => one.processor_name === name) ?? fromStorage(stored.data?.tasks.find((task) => task.processor_name === name)));

function picture(file, { newest, stored }, params, isLarge) {
  const say = (text) => h("span", { class: "nothing muted" }, text);
  if (!newest || !stored) return say("Loading");
  if (!file) return say(newest.ok && stored.ok && newest.data.complete && stored.data.complete ? "None yet" : "Unknown");
  const link = fileLink(file, address("overview", { ...params, file: file.task_id }), file.task_id === params.file, preview(file, "newest", isLarge ? "(max-width: 48rem) 100vw, 12rem" : "12rem"));
  link.setAttribute("aria-label", nameOf(file));
  return link;
}

/** What is older than the history that is read may still have its results in the storage. */
const fromStorage = (task) => task && { ...task, name: null, at: task.timestamp, state: "done" };
