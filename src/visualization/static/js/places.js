/** The places that measure the same, on one scale: the usual range of each as a bar, and the value now as a point on it. */

import { h, svg } from "./dom.js";
import { count, plural, words } from "./format.js";
import { round, scaleOf } from "./plot.js";
import { bare, beyond, latest, placeOf, scaled, to, unitOf } from "./signals.js";

const LOW = 24; // px, a row at least
const HIGH = 36;
const ON_A_PHONE = 44;
const MOST_ON_A_PHONE = 8;
const DOTS = 40; // more places than this are drawn as how many there are of each value
const BARS = 80;

const FEW = 12; // more places than this are not drawn as a line each

const SAID = { failing: "files fail", silent: "no file", unreachable: "no connection" };

/** Irregular ones first, by name. When not all fit, those that are furthest from the middle of their range come next. */
export function arranged(rows, folders, room) {
  const isWrong = (row) => row.isWrong;
  const name = (row) => placeOf(folders.get(row.folder));
  const away = ({ value, usual }) => (value === null || !usual ? -1 : Math.abs(value - (usual[0] + usual[1]) / 2) / ((usual[1] - usual[0]) / 2 || 1));
  const isShort = rows.length > room;
  const sorted = [...rows].sort((a, b) => isWrong(b) - isWrong(a) || (isShort ? away(b) - away(a) : 0) || name(a).localeCompare(name(b), "en", { numeric: true }));
  return isShort ? [sorted.slice(0, Math.max(1, room - 1)), sorted.slice(Math.max(1, room - 1))] : [sorted, []];
}

/** rows: { folder, value, usual, isWrong }. chosen: the place the page is about. onpoint(row or null): what the reader points at. */
export function places(rows, folders, signal, { chosen, onpoint, allHref }) {
  const list = h("div", { class: "places-list" });
  const box = h("section", { class: "places-of", "aria-label": "Places" }, h("h3", null, plural(rows.length, "place"), h("span", { class: "quiet" }, `${words(signal.metric)} now${unitOf(signal) ? `, ${unitOf(signal)}` : ""}`)), list);
  let drawn = "";
  const fit = () => {
    const [width, height] = [list.clientWidth, list.clientHeight];
    if (!width || drawn === `${width} ${height}`) return;
    drawn = `${width} ${height}`;
    const isPhone = matchMedia("(max-width: 48rem)").matches;
    const room = isPhone ? MOST_ON_A_PHONE : Math.max(2, Math.floor((height - 20) / LOW));
    const [shown, rest] = arranged(rows, folders, room);
    const tall = isPhone ? ON_A_PHONE : Math.max(LOW, Math.min(HIGH, Math.floor((height - 20) / (shown.length + (rest.length ? 1 : 0)))));
    const known = [...rows.map(({ value }) => value), ...shown.flatMap(({ usual }) => usual ?? [])].filter((value) => value !== null);
    if (!known.length) return;
    let [low, high] = [Math.min(...known), Math.max(...known)];
    const air = (high - low) * 0.04 || 1;
    [low, high] = [low - air, high + air];
    const x = (value) => `${round(((value - low) / (high - low)) * 100)}%`;
    const track = (...content) => svg("svg", { class: "track", width: "100%", height: tall, "aria-hidden": "true" }, content);
    const { values: marks, digits } = scaleOf(scaled(low, signal), scaled(high, signal), 4);
    list.replaceChildren(
      ...shown.map((row) => {
        const { state } = folders.get(row.folder);
        const said = row.isWrong && SAID[state];
        return h(
          "a",
          { class: `place ${row.isWrong ? "is-irregular" : ""}`, href: to({ metric: signal.metric, folder: row.folder }), "aria-current": row.folder === chosen && "true", onpointerenter: () => onpoint(row), onpointerleave: () => onpoint(null), onfocus: () => onpoint(row), onblur: () => onpoint(null) },
          h("span", { class: "place-name" }, placeOf(folders.get(row.folder))),
          track(point(row, state, x, tall)),
          h("span", { class: "place-value" }, said && h("em", null, said), !(state === "silent" && row.isWrong) && h("span", null, bare(row.value, signal))),
        );
      }),
      ...(rest.length ? [h("a", { class: "place is-rest", href: allHref }, h("span", { class: "place-name" }, `${count(rest.length)} more`), track(crowd(rest, x, tall, low, high)), h("span", { class: "place-value" }, standingOf(rest)))] : []),
      h("div", { class: "place is-scale", "aria-hidden": "true" }, h("span"), svg("svg", { class: "track", width: "100%", height: 20 }, marks.map((mark) => svg("text", { x: x(mark / scaled(1, signal)), y: 14, "text-anchor": "middle" }, bare(mark / scaled(1, signal), signal, digits)))), h("span")),
    );
  };
  new ResizeObserver(fit).observe(list);
  return box;
}

/** What can be said of all the places that are not named. */
const standingOf = (rows) => {
  const wrong = rows.filter((row) => row.isWrong).length;
  if (wrong) return h("em", null, `${count(wrong)} irregular`);
  return rows.every(({ value, usual }) => value !== null && usual && !beyond(value, usual)) ? "as usual" : "";
};

function point({ value, usual, isWrong }, state, x, tall) {
  const middle = tall / 2;
  const out = isWrong && state === "drifting" ? beyond(value, usual) : 0;
  return [
    usual && svg("line", { class: "usual-bar", x1: x(usual[0]), x2: x(usual[1]), y1: middle, y2: middle }),
    out !== 0 && svg("line", { class: "odd-line", x1: x(out < 0 ? usual[0] : usual[1]), x2: x(value), y1: middle, y2: middle, "stroke-width": 2 }),
    value !== null && svg("circle", { class: out || (isWrong && state === "silent") ? "hollow" : "point", cx: x(value), cy: middle, r: out ? 5 : 4 }),
  ];
}

/** Many places as marks, or as how many there are of each value. */
function crowd(rows, x, tall, low, high) {
  const known = rows.map(({ value }) => value).filter((value) => value !== null);
  if (known.length <= DOTS) return known.map((value) => svg("line", { class: "crowd-mark", x1: x(value), x2: x(value), y1: tall / 2 - 5, y2: tall / 2 + 5 }));
  const amounts = new Array(BARS).fill(0);
  for (const value of known) amounts[Math.max(0, Math.min(BARS - 1, Math.floor(((value - low) / (high - low)) * BARS)))] += 1;
  const most = Math.max(...amounts);
  return amounts.map((amount, i) => amount > 0 && svg("rect", { class: "crowd-bar", x: `${round((i / BARS) * 100)}%`, width: `${round(100 / BARS + 0.2)}%`, y: round(tall / 2 - Math.max(1, (amount / most) * tall * 0.4)), height: round(Math.max(2, (amount / most) * tall * 0.8)) }));
}

const quantile = (sorted, share) => sorted[Math.round((sorted.length - 1) * share)];

/** The places where all is well, in the form the server has for a cause. */
export function othersOf(rows) {
  const steps = rows[0]?.values.length ?? 0;
  const across = (share) => Array.from({ length: steps }, (_, i) => {
    const known = rows.map((row) => row.values[i]).filter((value) => value !== null).sort((a, b) => a - b);
    return known.length ? quantile(known, share) : null;
  });
  const now = rows.map((row) => latest(row.values)).filter((value) => value !== null).sort((a, b) => a - b);
  const isFew = rows.length <= FEW;
  return { count: rows.length, now: now.length ? [now[0], now.at(-1)] : null, lines: isFew ? rows.map((row) => row.values) : [], low: isFew ? [] : across(0.1), high: isFew ? [] : across(0.9), middle: across(0.5) };
}
