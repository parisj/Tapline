/** What the pages say about a signal: its value, what is usual, where it is measured, and what is wrong with it. */

import { UNKNOWN, count, number, percent, since, words } from "./format.js";
import { address } from "./router.js";

const minus = (text) => text.replaceAll("-", "\u2212");
const withUnit = (text, unit) => (unit ? `${text} ${unit}` : text);

/** As many digits as it takes to tell the ends of a range apart. The values of a signal have the same, so that they line up. */
const digitsOf = ([low, high]) => Math.min(6, Math.max(0, 1 - Math.floor(Math.log10(high - low || 1))));
const fixed = (value, digits) => value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });

/** A value as it is read: "2.35 mm/s", "93 %", or "61 % round" for the most frequent name. */
export function figure(value, { kind, unit, name, usual }) {
  if (value === null || value === undefined) return UNKNOWN;
  if (kind === "names") return `${percent(value)} ${words(name).toLowerCase()}`;
  if (kind === "share") return percent(value);
  return minus(withUnit(usual ? fixed(value, digitsOf(usual)) : number(value), unit));
}

/** The usual range without its unit, with as many digits as it takes to tell its ends apart: "21 to 26" */
export function range(usual, { kind }) {
  if (!usual) return UNKNOWN;
  const isShare = kind !== "number";
  const [low, high] = isShare ? usual.map((one) => one * 100) : usual;
  const [from, to] = [low, high].map((one) => fixed(one, isShare ? 0 : digitsOf(usual)));
  return minus(`${from} to ${to}`);
}

export const WRONG = ["failing", "silent", "unreachable", "drifting"];
export const isWrong = ({ state }) => WRONG.includes(state);

export const to = (params) => address("signals", params);

/** Where a folder is, in the words of its path: "Geneva, Line 3" */
export const placeOf = ({ name, group }) => (group ? `${words(group)}, ${words(name)}` : words(name));

/** What is wrong, as it is shown: { figure, of, name, where, why, href }. folders: all of them, by key. */
export function told(cause, folders) {
  const { kind, processor, metric, group } = { ...cause, group: cause.scope === "group" || cause.scope === "client" ? cause.name : null };
  const own = cause.folders.map((key) => folders.get(key)).filter(Boolean);
  const alike = [...folders.values()].filter((one) => (group ? one.group === group : cause.scope === "all" || one.processor === processor));
  const groups = [...new Set(own.map((one) => one.group))];
  const isOneGroup = own.length > 1 && !group && groups.length === 1 && groups[0];
  const all = isOneGroup ? alike.filter((one) => one.group === groups[0]) : alike;
  const share = `${count(own.length)} of ${count(all.length)}`;
  const figures = {
    failing: [percent(cause.failed / cause.files), "files failed"],
    silent: [since(cause.since), "since the last file"],
    unreachable: ["No connection", ""],
    drifting: [figure(cause.value, { kind: "number", ...cause.signal, usual: cause.usual }), `usually ${range(cause.usual, { kind: "number" })}`],
  };
  const href = own.length === 1 ? to({ metric: kind === "drifting" ? metric : null, folder: own[0].key }) : group ? to({ group }) : cause.scope === "all" ? to({}) : to({ metric, processor, group: isOneGroup || null });
  return {
    figure: figures[kind][0],
    of: figures[kind][1],
    name: group ? words(group) : cause.scope === "all" ? "Everything" : words(metric ?? processor ?? ""),
    where: own.length === 1 ? placeOf(own[0]) : isOneGroup ? `${words(groups[0])}, ${share}` : share,
    why: cause.reason,
    href,
  };
}

/** Those with a problem first, otherwise in the order they had. */
export const wrongFirst = (rows, hasProblem) => [...rows.filter(hasProblem), ...rows.filter((one) => !hasProblem(one))];

const mean = (values) => {
  const known = values.filter((value) => value !== null && value !== undefined);
  return known.length ? known.reduce((sum, value) => sum + value, 0) / known.length : null;
};

/** Several rows of folders as one: the middle of their values, of their usual ranges and of their courses. */
export function together(rows) {
  const usual = rows.map((row) => row.usual).filter(Boolean);
  const begins = rows.map((row) => row.since).filter(Boolean);
  return {
    value: mean(rows.map((row) => row.value)),
    usual: usual.length ? [0, 1].map((end) => mean(usual.map((one) => one[end]))) : null,
    values: (rows[0]?.values ?? []).map((_, i) => mean(rows.map((row) => row.values[i]))),
    since: begins.length ? Math.min(...begins) : null,
  };
}

const plain = (text) => text.toLowerCase().replaceAll("_", " ");

/** Whether something has every word of a text in one of its names. */
export function fits(text, ...names) {
  const all = plain(names.filter(Boolean).join(" "));
  return plain(text ?? "").split(/\s+/).every((word) => all.includes(word));
}
