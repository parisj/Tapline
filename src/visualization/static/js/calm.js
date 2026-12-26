/** The signals that are as usual: name, course between the ends of the usual range, and the value now. */

import { spark } from "./course.js";
import { h } from "./dom.js";
import { UNKNOWN, clock, count, words } from "./format.js";
import { bare, beyond, full, latest, oldTime, range, standing, to, unitOf } from "./signals.js";
import { figure } from "./subject.js";

const TALLEST = 100; // px, a row
const LEAST = 40;
const TIGHT = 48; // below it there is no room for the ends of the range
const TILE = { least: 72, most: 200 };
const ON_A_PHONE = 8;
const PHONE = "(max-width: 48rem)";

/** How many rows there is room for, and how high each is. One of them leads to the others when not all fit. */
export function shareOut(room, all, columns = 1, { least = LEAST, most = TALLEST } = {}) {
  const lines = Math.ceil(all / columns);
  const height = Math.min(most, Math.floor(room / lines));
  if (height >= least) return { shown: all, height };
  const fit = Math.max(1, Math.floor(room / least));
  return { shown: Math.max(1, fit * columns - 1), height: Math.min(most, Math.floor(room / fit)) };
}

/** signal: as the server describes it. more: what stands beside its name. trouble: what is wrong, where the value does not say it. */
export function signalRow(signal, times, { href, name = words(signal.metric), more, trouble, isTight }) {
  const value = latest(signal.values);
  const measured = oldTime(signal.values, times);
  const beside = [!signal.since && beyond(value, signal.usual) !== 0 && standing(value, signal).replace(/^.*(?=(above|below))/, ""), measured && `at ${clock(measured)}`].filter(Boolean).join(", ");
  const now = h("span", { class: "signal-value" }, figure(bare(value, signal), value === null ? "" : unitOf(signal)), beside && h("em", null, beside));
  const usual = [...now.childNodes];
  const read = (moment) => now.replaceChildren(...(moment ? [...figure(bare(moment.value, signal), unitOf(signal)), h("em", null, clock(moment.time))].filter(Boolean) : usual));
  return h(
    "a",
    { class: `signal ${signal.since ? "is-irregular" : ""}`, href, "data-item": true, "aria-label": [name, more, trouble, full(value, signal), beside, signal.usual && `usually ${range(signal.usual, signal)}`].filter(Boolean).join(", ") },
    h("span", { class: "signal-name" }, h("span", null, name), more && h("i", null, more), trouble && h("b", null, trouble)),
    spark(signal, times, { hasLimits: !isTight, onread: read }),
    now,
  );
}

/** How many are as usual. While nobody knows what is usual, it only says what these are. */
function title(signals) {
  const well = signals.filter(({ values, usual }) => usual && latest(values) !== null && !beyond(latest(values), usual)).length;
  return h("h2", null, well ? "As usual " : "Signals ", h("i", null, count(well || signals.length)));
}

/** The list takes the height there is. hrefOf: signal -> address. unread: what stands there instead when nobody knows the signals. */
export function calmList(signals, times, hrefOf, facts, unread) {
  const rows = h("ul", { class: "signals" });
  const list = h("section", { class: "calm", "aria-label": "As usual" }, unread || h("div", { class: "calm-head" }, title(signals), h("span", null, "6 h"), h("span", null, "usually"), h("span", null, "now")), rows, facts);
  let drawn = "";
  const fit = () => {
    if (!list.isConnected) return;
    const isPhone = matchMedia(PHONE).matches;
    const columns = getComputedStyle(rows).gridTemplateColumns.split(" ").length;
    const isTiled = Boolean(list.closest(".is-still")) && !isPhone;
    const room = list.clientHeight - rows.offsetTop + list.offsetTop - (facts?.offsetHeight ?? 0) - 28;
    const { shown, height } = isPhone ? { shown: Math.min(ON_A_PHONE, signals.length), height: 60 } : shareOut(room, signals.length, columns, isTiled ? TILE : undefined);
    const key = `${shown} ${height}`;
    if (drawn === key || !signals.length) return;
    drawn = key;
    rows.style.setProperty("--row", `${height}px`);
    rows.classList.toggle("is-tight", height < TIGHT);
    const isTight = height < TIGHT;
    rows.replaceChildren(...signals.slice(0, shown).map((signal) => h("li", null, signalRow(signal, times, { href: hrefOf(signal), isTight }))), ...(shown < signals.length ? [h("li", null, h("a", { class: "signal is-all", href: to({}), "data-item": true }, `${count(signals.length - shown)} more`))] : []));
  };
  new ResizeObserver(fit).observe(list);
  return list;
}

/** What the machine does: [[name, before, now], ...] */
export const work = (rows) => h("dl", { class: "pace" }, rows.map(([name, before, now]) => h("div", null, h("dt", null, name), h("dd", { class: "before" }, before === null ? "" : `before ${before ?? UNKNOWN}`), h("dd", null, now ?? UNKNOWN))));
