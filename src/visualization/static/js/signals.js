/** What the pages say about a signal: its value, what is usual, where it is measured, and what is wrong with it. */

import { UNKNOWN, clock, count, number, percent, plural, since, words } from "./format.js";
import { address } from "./router.js";

export const minus = (text) => text.replaceAll("-", "\u2212");
const fixed = (value, digits) => minus((Math.abs(value) < 0.5 * 10 ** -digits ? 0 : value).toLocaleString("en-US", { minimumFractionDigits: value === 0 ? 0 : digits, maximumFractionDigits: digits }));

const isShare = ({ kind }) => kind === "share" || kind === "names";

/** One precision for a signal, taken from the width of its usual range, so that its numbers line up. */
export function digitsOf({ usual, ...signal }) {
  if (isShare(signal)) return 0;
  if (!usual) return null;
  const width = usual[1] - usual[0];
  return width >= 25 ? 0 : width >= 1 ? 1 : width >= 0.1 ? 2 : width >= 0.01 ? 3 : Math.min(6, 1 - Math.floor(Math.log10(width || 1)));
}

/** A share is read in percent. */
export const scaled = (value, signal) => (isShare(signal) ? value * 100 : value);

export const unitOf = ({ unit, name, ...signal }) => (signal.kind === "names" ? `% ${words(name).toLowerCase()}` : isShare(signal) ? "%" : (unit ?? ""));

/** A value without its unit: "\u221224.3" */
export function bare(value, signal, digits = digitsOf(signal)) {
  if (value === null || value === undefined) return UNKNOWN;
  return digits === null ? minus(number(value)) : fixed(scaled(value, signal), digits);
}

/** A value with its unit: "2.35 mm/s", "93 %", or "61 % round" for the most frequent name. */
export const full = (value, signal) => (value === null || value === undefined ? UNKNOWN : [bare(value, signal), unitOf(signal)].filter(Boolean).join("\u00a0"));

/** The usual range without its unit: "21 to 26" */
export const range = (usual, signal) => (usual ? `${bare(usual[0], { ...signal, usual })} to ${bare(usual[1], { ...signal, usual })}` : UNKNOWN);

/** How far a value is outside of its usual range: negative below it, positive above, 0 inside. */
export const beyond = (value, usual) => (!usual || value === null || value === undefined ? 0 : value < usual[0] ? value - usual[0] : value > usual[1] ? value - usual[1] : 0);

/** The last value of a course that is known. */
export const latest = (values) => values.findLast((value) => value !== null) ?? null;

export const WRONG = ["failing", "silent", "unreachable", "drifting"];
export const isWrong = ({ state }) => WRONG.includes(state);

export const to = (params) => address("signals", params);

/** Where a folder is, in the words of its path: "Geneva, Line 3" */
export const placeOf = ({ name, group }) => (group ? `${words(group)}, ${words(name)}` : words(name));

/** Values that left their range first, then files that fail, then places that are silent, and one of each before a second. */
const ORDER = ["drifting", "failing", "silent", "unreachable"];

/** The causes in the order they are shown. It only changes when a cause begins or ends, so that a screen on a wall is calm. */
export function inOrder(causes) {
  const sorted = [...causes].sort((a, b) => ORDER.indexOf(a.kind) - ORDER.indexOf(b.kind) || b.folders.length - a.folders.length || a.since - b.since);
  const seen = new Set();
  const isFirst = ({ kind }) => !seen.has(kind) && Boolean(seen.add(kind));
  const first = sorted.filter(isFirst);
  return [...first, ...sorted.filter((one) => !first.includes(one))];
}

/** Where a cause is: "Geneva, Line 3", "Zurich, 4 of 6" or "12 of 40". folders: all of them, by key. */
export function whereOf({ folders: wrong, scope, name, processor }, folders) {
  const own = wrong.map((key) => folders.get(key)).filter(Boolean);
  if (own.length === 1) return placeOf(own[0]);
  const isWide = scope === "group" || scope === "client";
  const groups = new Set(own.map((one) => one.group));
  const group = isWide ? name : groups.size === 1 ? own[0]?.group : null;
  const alike = [...folders.values()].filter((one) => (group ? one.group === group : true) && (isWide || scope === "all" || one.processor === processor));
  const share = `${count(own.length)} of ${count(alike.length)}`;
  return group && !isWide ? `${words(group)}, ${share}` : share;
}

/** What a cause is about: every signal it concerns, the one that stands for it first. */
export function namesOf(cause, signals, folders) {
  if (cause.scope === "all") return "Everything";
  if (cause.scope === "group" || cause.scope === "client") return words(cause.name);
  const processor = folders.get(cause.folders[0])?.processor;
  const all = cause.kind === "silent" || cause.kind === "unreachable" ? signals.filter((one) => one.processor === processor).map(({ metric }) => metric) : [];
  const names = [...new Set([cause.metric, ...all].filter(Boolean))].map(words);
  if (!names.length) return words(processor ?? "");
  return names.length > 2 ? `${names[0]} and ${names.length - 1} more` : names.join(", ");
}

export function hrefOfCause({ kind, scope, name, metric, processor, folders }) {
  if (scope === "all") return to({});
  if (scope === "group" || scope === "client") return to({ group: name });
  if (folders.length === 1) return to({ metric, folder: folders[0] });
  return to({ metric, processor });
}

/** The number that says how bad it is, with its unit, and one short statement about it. now: seconds. */
export function said(cause, now) {
  const { kind, failed, files, since: begin, usual, values } = cause;
  if (kind === "failing") return { number: files ? bareShare(failed / files) : UNKNOWN, unit: "%", statement: `${count(failed)} of ${plural(files, "file")} failed since ${clock(begin)}`, brief: `${count(failed)} of ${count(files)} failed since ${clock(begin)}` };
  if (kind === "silent") return { ...lasting(begin, now), statement: `since the last file at ${clock(begin)}` };
  if (kind === "unreachable") return { number: "No connection", unit: "", statement: "" };
  const signal = { kind: cause.kind_of_value, unit: cause.unit, usual };
  const value = latest(values) ?? cause.value;
  const out = beyond(value, usual);
  return { number: bare(value, signal), unit: unitOf(signal), statement: out ? `${full(Math.abs(out), signal)} ${out < 0 ? "below" : "above"} usual since ${clock(begin)}` : `outside of usual since ${clock(begin)}` };
}

const bareShare = (share) => percent(share).replace(" %", "");

function lasting(begin, now) {
  const [, hours, minutes] = /^(?:(\d+) h ?)?(?:(\d+) min)?$/.exec(since(begin, now)) ?? [];
  return hours ? { number: hours, unit: `h${minutes ? ` ${minutes} min` : ""}` } : { number: minutes ?? "0", unit: "min" };
}

const often = (seconds) => (seconds < 90 ? `every ${Math.round(seconds)} s` : seconds < 5400 ? `every ${Number((seconds / 60).toFixed(seconds < 600 ? 1 : 0))} min` : `every ${Number((seconds / 3600).toFixed(1))} h`);
const about = (value) => (value === null || value === undefined ? UNKNOWN : value < 20 ? `about ${value}` : `about ${count(Math.round(value / 10) * 10)}`);

/** What the number is compared with: [[name, text], ...]. What nobody knows is a dash. */
export function compared(cause) {
  const { kind, values, usual, others, before, took } = cause;
  const signal = { kind: cause.kind_of_value, unit: cause.unit, usual };
  if (kind === "drifting") {
    const value = latest(values);
    const change = value === null || before === null || before === undefined ? null : value - before;
    return [
      ["Before", full(before, signal)],
      [took ? `Change in ${since(0, took)}` : "Change", change === null ? UNKNOWN : `${change > 0 ? "+" : ""}${full(change, signal)}`],
      others?.now && [plural(others.count, "other"), others.now[0] === others.now[1] ? full(others.now[0], signal) : `${bare(others.now[0], signal)} to ${full(others.now[1], signal)}`],
    ].filter(Boolean);
  }
  if (kind === "failing") {
    const { failures, elsewhere } = cause;
    return [["Before", failures?.failed_before === null || !failures ? UNKNOWN : `${count(failures.failed_before)} failed`], elsewhere && [words(elsewhere.group), `${count(elsewhere.wrong)} of ${count(elsewhere.of)}`]].filter(Boolean);
  }
  if (kind === "silent") return [["Usually", cause.every ? often(cause.every) : UNKNOWN], ["Missing", cause.missing ? `${about(cause.missing)} files` : UNKNOWN]];
  return [];
}

/** Those with a problem first, otherwise in the order they had. */
export const wrongFirst = (rows, hasProblem) => [...rows.filter(hasProblem), ...rows.filter((one) => !hasProblem(one))];

const plain = (text) => text.toLowerCase().replaceAll("_", " ");

/** Whether something has every word of a text in one of its names. */
export function fits(text, ...names) {
  const all = plain(names.filter(Boolean).join(" "));
  return plain(text ?? "").split(/\s+/).every((word) => all.includes(word));
}
