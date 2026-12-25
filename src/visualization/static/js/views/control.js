/** Everything at a glance: what is wrong with its evidence, and how every signal does. */

import { failure, get } from "../api.js";
import { causeCard, causeLine, newestCard, rowsHead, signalRow } from "../board.js";
import { h } from "../dom.js";
import { keepFitted } from "../fit.js";
import { count, plural, words } from "../format.js";
import { MISSING, empty, link, loading, notice } from "../parts.js";
import { rangeChoice } from "../range.js";
import { address } from "../router.js";
import { to, wrongFirst } from "../signals.js";

const CARDS = 3;
const MOST_LINES = 4;
const ROWS_ON_A_PHONE = 8;

export const title = () => "Control center";

export const load = ({ range }) => ({ signals: get("signals", { range }), status: get("status") });

export const keyOf = ({ processor, metric }) => JSON.stringify([processor, metric]);

const heading = () => h("h1", { class: "unseen", tabindex: "-1" }, "Control center");

export function render({ signals: answer, status }, { range }) {
  if (!answer) return [heading(), loading()];
  const services = status?.data?.services ?? [];
  if (!answer.ok) return [heading(), notice(failure(answer, "The signals are"))];
  const { available, complete, attention, folders: all, load: work, newest, signals, times } = answer.data;
  if (!all.length) return [heading(), empty(["No folder is watched yet. ", link("pipeline", { add: "folder" }, h("span", { class: "link" }, "Add a folder"))])];
  const reason = available ? null : services.some(({ name, state }) => name === "Prometheus" && state === "up") ? "no_pipeline_data" : "prometheus_unreachable";
  const folders = new Map(all.map((folder) => [folder.key, folder]));
  const byKey = new Map(signals.map((signal) => [keyOf(signal), signal]));
  const cards = attention.length ? attention.slice(0, CARDS).map((cause) => causeCard(cause, folders, times, byKey.get(keyOf(cause)))) : newest.map((one) => newestCard(one, folders, byKey.get(keyOf(one))));
  const others = attention.slice(CARDS);
  const board = h(
    "div",
    { class: "board", "data-most": ROWS_ON_A_PHONE },
    machine(services, work),
    cards.length > 0 && h("section", { class: `cards of-${cards.length}`, "aria-label": attention.length ? "Problems" : "Newest files" }, cards),
    others.length > 0 && h("p", { class: "other-causes" }, others.slice(0, MOST_LINES).map((cause) => causeLine(cause, folders, byKey.get(keyOf(cause)))), others.length > MOST_LINES && h("a", { class: "muted", href: to({}) }, `${count(others.length - MOST_LINES)} more`)),
    signals.length > 0 && [
      h("section", { class: "signal-rows", "aria-label": "Signals" }, rowsHead(times, "Usually", rangeChoice(range, (value) => address("control", { range: value }))), wrongFirst(signals, ({ wrong }) => wrong > 0).map((signal) => row(signal, attention, folders, times))),
      h("p", { class: "more-signals", hidden: true }, h("a", { href: to({}) })),
    ],
  );
  return [heading(), reason && status && notice(MISSING[reason]), keepFitted(board), !signals.length && complete && empty("Nothing was measured yet. Put a file into one of the watched folders.")];
}

/** A row of the table: a metric in all its folders. */
export function row(signal, attention, folders, times) {
  const own = attention.filter((cause) => cause.folders.some((key) => folders.get(key)?.processor === signal.processor) && (cause.kind !== "drifting" || cause.metric === signal.metric));
  const isSilent = signal.wrong === signal.folders && own.every(({ kind }) => ["silent", "unreachable"].includes(kind));
  return signalRow({ ...signal, isSilent }, times, {
    href: hrefOf(signal, folders),
    name: words(signal.metric),
    more: words(signal.processor),
    isOut: signal.folders === 1 && own.some(({ kind }) => kind === "drifting"),
  });
}

/** A signal that is measured in one folder has no level of its own. */
export function hrefOf({ metric, processor, folders: many }, folders) {
  const only = many === 1 && [...folders.values()].find((folder) => folder.processor === processor);
  return only ? to({ metric, folder: only.key }) : to({ metric, processor });
}

/** What is about the machine and not about a signal stands above everything. */
function machine(services, { behind_minutes: minutes, waiting }) {
  const line = (figure, name, where) => h("a", { class: "machine", href: address("system") }, h("span", { class: "hot" }, figure), h("span", null, name), where && h("span", { class: "muted" }, where));
  return [
    services.filter(({ state }) => state === "down").map(({ name }) => line("No answer", name)),
    minutes && line(`${Math.round(minutes)} min behind`, "All files", `${plural(waiting, "file")} waiting`),
  ];
}
