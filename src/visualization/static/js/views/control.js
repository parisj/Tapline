/** What is wrong, said completely, and beside it everything that is as usual. It fits on one screen. */

import { failure, get } from "../api.js";
import { calmList, work } from "../calm.js";
import { previewOf } from "../drawing.js";
import { h } from "../dom.js";
import { clock, count, number, plural } from "../format.js";
import { MISSING, UNREAD, empty, link, loading, notice } from "../parts.js";
import { address } from "../router.js";
import { hrefOfCause, inOrder, namesOf, said, to, whereOf } from "../signals.js";
import { causeSubject } from "../subject.js";

const LARGE = 3; // causes that are said completely
const SHORT = 4; // causes below them
const PERIOD = "6h"; // always the same, so that a screen on a wall always says the same

export const title = () => "Control center";

export const load = () => {
  const signals = get("signals", { range: PERIOD });
  return { signals, status: get("status"), previews: signals.then(previewsOf) };
};

/** What is in the files that failed, by their task. */
async function previewsOf({ data }) {
  const files = inOrder(data?.attention ?? []).slice(0, LARGE).filter(({ kind, file }) => kind === "failing" && file).map(({ file }) => file);
  return Object.fromEntries(await Promise.all(files.map(async (file) => [file.task_id, (await previewOf(file)).data])));
}

const heading = () => h("h1", { class: "unseen", tabindex: "-1" }, "Control center");

export function render({ signals: answer, status, previews }) {
  if (!answer) return [heading(), loading()];
  const services = status?.data?.services ?? [];
  if (!answer.ok) return [heading(), notice(failure(answer, "The signals are"))];
  const { available, complete, attention, folders: all, load: busy, pace, signals, times } = answer.data;
  if (!all.length) return [heading(), empty(["No folder is watched yet. ", link("pipeline", { add: "folder" }, h("span", { class: "link" }, "Add a folder"))])];
  const reason = available ? null : services.some(({ name, state }) => name === "Prometheus" && state === "up") ? "no_pipeline_data" : "prometheus_unreachable";
  const folders = new Map(all.map((folder) => [folder.key, folder]));
  const causes = inOrder(attention);
  const known = { signals, folders, times };
  const calm = signals.filter(({ wrong }) => !wrong);
  const [first, ...others] = causes.slice(0, LARGE).map((cause, i) => causeSubject(cause, known, { look: i ? "is-half" : "is-hero", preview: previews?.[cause.file?.task_id] }));
  return [
    heading(),
    ...machine(services, busy),
    reason && status && notice(MISSING[reason]),
    signals.length > 0 || causes.length > 0
      ? h(
          "div",
          { class: `center ${causes.length ? "" : "is-still"}` },
          causes.length > 0 && h("section", { class: `irregular ${others.length ? "" : "is-alone"}`, "aria-label": "Irregular" }, first, others.length > 0 && h("div", { class: "pair" }, others), causes.length > LARGE && further(causes.slice(LARGE), known)),
          calmList(calm, times, (signal) => hrefOf(signal, folders, isTwice(signal, signals)), figures(all, pace, busy)),
        )
      : complete
        ? empty("Nothing was measured yet. Put a file into one of the watched folders.")
        : notice(UNREAD),
  ];
}

/** Causes for which there is no room to be said completely. */
function further(causes, { signals, folders, times }) {
  const shown = causes.length > SHORT ? causes.slice(0, SHORT - 1) : causes;
  const rest = causes.slice(shown.length);
  return h(
    "div",
    { class: "further" },
    shown.map((cause) => {
      const { number: value, unit } = said(cause, times.at(-1));
      return h("a", { href: hrefOfCause(cause), "data-item": true }, h("b", null, namesOf(cause, signals, folders)), " ", h("i", null, [value, unit].filter(Boolean).join(" ")), h("span", null, `${cause.since ? `Since ${clock(cause.since)}, ` : ""}${whereOf(cause, folders)}`));
    }),
    rest.length > 0 && h("a", { href: to({}), "data-item": true }, h("b", null, `${count(rest.length)} more`), h("span", null, rest.map((cause) => namesOf(cause, signals, folders)).join(", "))),
  );
}

const one = (value) => (value === null || value === undefined ? null : number(Number(value.toFixed(1))));

/** Whether the machine keeps up, and how much is as it should be. */
function figures(folders, pace, { is_stuck: isStuck, waiting, behind_minutes: behind }) {
  const hourly = (value) => (value === null || value === undefined ? null : count(Math.round(value * 60)));
  const well = folders.filter(({ state }) => state === "well").length;
  const isKnown = folders.some(({ state }) => state !== "unknown");
  return work([
    ["Files per minute", one(pace?.before), one(pace?.now)],
    ["Failed per hour", hourly(pace?.failed_before), hourly(pace?.failed_now)],
    ["Places as usual", null, isKnown ? `${count(well)} of ${count(folders.length)}` : null],
    ...(isStuck || behind ? [["Waiting files", null, count(waiting)]] : []),
  ]);
}

/** Whether the same metric is also measured by another version of its processor. */
export const isTwice = (signal, signals) => signals.some((other) => other !== signal && other.metric === signal.metric && other.processor === signal.processor);

export function hrefOf({ metric, processor, version }, _folders, twice) {
  return to({ metric, processor, version: twice ? version : null });
}

/** What is about the machine and not about a signal stands above everything. */
function machine(services, { behind_minutes: minutes, waiting, is_stuck: isStuck }) {
  const line = (figure, name, where) => h("a", { class: "machine", href: address("system") }, h("span", { class: "hot" }, figure), h("span", null, name), where && h("span", { class: "muted" }, where));
  return [
    ...services.filter(({ state }) => state === "down").map(({ name }) => line("No answer", name)),
    isStuck && line("Nothing finished", "All files", `${plural(waiting, "file")} waiting for 10 min`),
    minutes && line(`${Math.round(minutes)} min behind`, "All files", `${plural(waiting, "file")} waiting`),
  ];
}
