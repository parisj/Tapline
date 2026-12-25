/** Everything at a glance: what is wrong with its evidence, and how every signal does. */

import { failure, get } from "../api.js";
import { causeCard, causeLine, newestCard, rowsHead, signalRow } from "../board.js";
import { h } from "../dom.js";
import { keepFitted } from "../fit.js";
import { count, plural, words } from "../format.js";
import { MISSING, UNREAD, empty, link, loading, notice } from "../parts.js";
import { rangeChoice } from "../range.js";
import { address } from "../router.js";
import { to, wrongFirst } from "../signals.js";

const CARDS = 3;
const MOST_LINES = 4;
const ROWS_ON_A_PHONE = 8;

export const title = () => "Control center";

export const load = ({ range }) => ({ signals: get("signals", { range }), status: get("status") });


const heading = () => h("h1", { class: "unseen", tabindex: "-1" }, "Control center");

export function render({ signals: answer, status }, { range }) {
  if (!answer) return [heading(), loading()];
  const services = status?.data?.services ?? [];
  if (!answer.ok) return [heading(), notice(failure(answer, "The signals are"))];
  const { available, complete, attention, folders: all, load: work, newest, signals, times } = answer.data;
  if (!all.length) return [heading(), empty(["No folder is watched yet. ", link("pipeline", { add: "folder" }, h("span", { class: "link" }, "Add a folder"))])];
  const reason = available ? null : services.some(({ name, state }) => name === "Prometheus" && state === "up") ? "no_pipeline_data" : "prometheus_unreachable";
  const folders = new Map(all.map((folder) => [folder.key, folder]));
  /** The signal of a metric in a folder. A processor can be in use in two versions, and each has signals of its own. */
  const signalOf = (metric, folder) => signals.find((one) => one.metric === metric && one.processor === folders.get(folder)?.processor);
  const cards = attention.length ? attention.slice(0, CARDS).map((cause) => causeCard(cause, folders, times, signalOf(cause.metric, cause.folders[0]))) : newest.map((one) => newestCard(one, folders, signalOf(one.metric, one.folder)));
  const others = attention.slice(CARDS);
  const board = h(
    "div",
    { class: "board", "data-most": ROWS_ON_A_PHONE },
    machine(services, work),
    cards.length > 0 && h("section", { class: `cards of-${cards.length}`, "aria-label": attention.length ? "Problems" : "Newest files" }, cards),
    others.length > 0 && h("p", { class: "other-causes" }, others.slice(0, MOST_LINES).map((cause) => causeLine(cause, folders, signalOf(cause.metric, cause.folders[0]))), others.length > MOST_LINES && h("a", { class: "muted", href: to({}) }, `${count(others.length - MOST_LINES)} more`)),
    signals.length > 0 && [
      h("section", { class: "signal-rows", "aria-label": "Signals" }, rowsHead(times, "Usually", rangeChoice(range, (value) => address("control", { range: value }))), wrongFirst(signals, ({ wrong }) => wrong > 0).map((signal) => row(signal, signals, attention, folders, times))),
      h("p", { class: "more-signals", hidden: true }, h("a", { href: to({}) })),
    ],
  );
  return [heading(), reason && status && notice(MISSING[reason]), keepFitted(board), !signals.length && (complete ? empty("Nothing was measured yet. Put a file into one of the watched folders.") : notice(UNREAD))];
}

/** A row of the table: a metric in all its folders. */
export function row(signal, signals, attention, folders, times) {
  const twice = isTwice(signal, signals);
  const own = attention.filter((cause) => cause.folders.some((key) => folders.get(key)?.processor === signal.processor) && (cause.kind !== "drifting" || cause.metric === signal.metric));
  const isSilent = signal.wrong === signal.folders && own.every(({ kind }) => ["silent", "unreachable"].includes(kind));
  return signalRow({ ...signal, isSilent }, times, {
    href: hrefOf(signal, folders, twice),
    name: words(signal.metric),
    more: `${words(signal.processor)}${twice ? ` ${signal.version}` : ""}`,
    isOut: signal.folders === 1 && own.some(({ kind }) => kind === "drifting"),
  });
}

/** Whether the same metric is also measured by another version of its processor. */
export const isTwice = (signal, signals) => signals.some((one) => one !== signal && one.metric === signal.metric && one.processor === signal.processor);

/** A signal that is measured in one folder has no level of its own. */
export function hrefOf({ metric, processor, version, folders: many }, folders, twice) {
  if (twice) return to({ metric, processor, version });
  const only = many === 1 && [...folders.values()].find((folder) => folder.processor === processor);
  return only ? to({ metric, folder: only.key }) : to({ metric, processor });
}

/** What is about the machine and not about a signal stands above everything. */
function machine(services, { behind_minutes: minutes, waiting, is_stuck: isStuck }) {
  const line = (figure, name, where) => h("a", { class: "machine", href: address("system") }, h("span", { class: "hot" }, figure), h("span", null, name), where && h("span", { class: "muted" }, where));
  return [
    services.filter(({ state }) => state === "down").map(({ name }) => line("No answer", name)),
    isStuck && line("Nothing finished", "All files", `${plural(waiting, "file")} waiting for 10 min`),
    minutes && line(`${Math.round(minutes)} min behind`, "All files", `${plural(waiting, "file")} waiting`),
  ];
}
