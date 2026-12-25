/** The parts the control center and the signals share: a card for each cause, and a row for each signal. */

import { curve } from "./curve.js";
import { h } from "./dom.js";
import { nameOf, preview } from "./file.js";
import { count, words } from "./format.js";
import { when } from "./parts.js";
import { figure, isWrong, placeOf, range, to, told } from "./signals.js";
import { timeline } from "./timeline.js";

const WIDE = "(max-width: 48rem) 100vw, 34rem";

/** One card: the evidence above, below it the figure, and what it is about. */
const card = ({ evidence, figure: text, of, name, where, why, href }, isHot) =>
  h(
    "a",
    { class: "card", href },
    h("div", { class: "evidence" }, evidence),
    h("p", { class: "card-figure" }, h("span", { class: isHot && "hot" }, text), of && h("span", { class: "muted" }, ` ${of}`)),
    h("div", { class: "card-name" }, h("h2", null, name), h("span", { class: "muted" }, where)),
    why && h("p", { class: "card-why muted" }, why),
  );

/** What is wrong, one card for each cause. A file that failed is shown itself, everything else by its course. */
export function causeCard(cause, folders, times, signal) {
  const about = told({ ...cause, signal }, folders);
  const isFile = cause.kind === "failing" && cause.file;
  const evidence = isFile ? preview(cause.file, "sight", WIDE) : cause.values.length > 0 && curve({ ...cause, isSilent: ["silent", "unreachable"].includes(cause.kind) }, times);
  return card({ ...about, evidence }, true);
}

/** While all is well: the newest file of a few processors, and what is measured there. */
export function newestCard({ file, folder, metric, value, usual }, folders, signal) {
  return card({
    evidence: preview(file, "sight", WIDE),
    figure: figure(value, { ...signal, usual }),
    of: usual && `usually ${range(usual, signal)}`,
    name: words(metric),
    where: placeOf(folders.get(folder) ?? { name: nameOf(file) }),
    href: to({ metric, folder }),
  });
}

/** Causes for which there is no room as a card. */
export const causeLine = (cause, folders, signal) => {
  const { figure: text, name, where, href } = told({ ...cause, signal }, folders);
  return h("a", { href }, h("span", { class: "hot" }, text), h("span", null, name), h("span", { class: "muted" }, where));
};

export const rowsHead = (times, last, first) => h("div", { class: "signal-row signal-names muted" }, h("span", null, first), h("span"), timeline(times), h("span", null, last));

/** A signal in all its folders, or in some of them. */
export function signalRow(signal, times, { href, name, more, isOut }) {
  return h(
    "a",
    { class: "signal-row", href, "data-wrong": signal.wrong > 0 && count(signal.wrong) },
    h("span", { class: "signal-name" }, h("strong", null, name), more && h("span", { class: "muted" }, more), signal.wrong > 0 && signal.folders > 1 && h("span", { class: "hot" }, `${count(signal.wrong)} of ${count(signal.folders)}`)),
    h("span", { class: `num ${isOut ? "hot" : ""}` }, figure(signal.value, signal)),
    curve({ ...signal, isSilent: signal.isSilent }, times),
    h("span", { class: "num muted signal-usual" }, range(signal.usual, signal)),
  );
}

/** A signal in one folder. */
export function folderRow(row, folder, times, { href, more }) {
  const isSilent = ["silent", "unreachable"].includes(folder.state);
  const isDrifting = folder.state === "drifting" && Boolean(row.since);
  return h(
    "a",
    { class: "signal-row", href, "data-state": folder.state },
    h("span", { class: "signal-name" }, h("strong", null, words(folder.name)), more && h("span", { class: "muted" }, more)),
    h("span", { class: `num ${isDrifting ? "hot" : ""}` }, figure(row.value, row)),
    curve({ ...row, since: isWrong(folder) ? row.since : null, isSilent }, times),
    h("span", { class: `num ${isSilent ? "hot" : folder.state === "failing" ? "hot" : "muted"}` }, folder.state === "failing" ? "Failing" : folder.last ? when(typeof folder.last === "number" ? new Date(folder.last * 1000).toISOString() : folder.last) : "–"),
  );
}
