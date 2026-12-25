import assert from "node:assert/strict";
import { test } from "node:test";

import { beyond, compared, fits, full, hrefOfCause, inOrder, namesOf, range, said, scaled, whereOf, wrongFirst } from "../../src/visualization/static/js/signals.js";

const NOW = new Date(2026, 0, 31, 14, 0).getTime() / 1000;
const folder = (key, group, processor = "scan") => [key, { key, name: key.split("_").slice(1).join("_"), group, processor }];
const FOLDERS = new Map([folder("a_host_1", "a"), folder("a_host_2", "a"), folder("a_host_3", "a"), folder("b_host_1", "b"), folder("b_line_1", "b", "sound")]);
const SIGNALS = ["errors", "warnings", "lines"].map((metric) => ({ metric, processor: "scan" })).concat({ metric: "loudness", processor: "sound" });
const cause = (kind, folders, more = {}) => ({ kind, folders, scope: folders.length > 1 ? "kin" : "folder", processor: "scan", metric: "errors", since: NOW - 1800, failed: 2, files: 5, usual: [1, 2], values: [1.5, 9, null], kind_of_value: "number", unit: "dB", ...more });
const spaced = (text) => text.replaceAll("\u00a0", " ");

test("a value is read with its unit, and has as many digits as its usual range asks for", () => {
  const read = (value, signal) => spaced(full(value, signal));
  assert.equal(read(-24.26, { kind: "number", unit: "dB", usual: [-26, -21] }), "\u221224.3 dB");
  assert.equal(read(2.56502, { kind: "number", unit: "mm/s", usual: [2.2, 2.6] }), "2.57 mm/s");
  assert.equal(read(121.4, { kind: "number", usual: [95, 160] }), "121");
  assert.equal(read(0, { kind: "number", usual: [0, 17.4] }), "0");
  assert.equal(read(-0.01, { kind: "number", usual: [-1, 1] }), "0.0"); // never minus nothing
  assert.equal(read(0.61, { kind: "names", name: "half_open" }), "61 % half open");
  assert.equal(read(null, { kind: "number" }), "\u2013");
  assert.equal(range([0.0914, 0.2204], { kind: "number" }), "0.09 to 0.22");
  assert.equal(range(null, { kind: "number" }), "\u2013");
  assert.equal(scaled(0.5, { kind: "share" }), 50);
});

test("how far a value is outside is counted from the nearer end of the usual range", () => {
  assert.deepEqual([beyond(7, [1, 5]), beyond(0, [1, 5]), beyond(3, [1, 5]), beyond(null, [1, 5]), beyond(3, null)], [2, -1, 0, 0, 0]);
});

test("a cause says how much, and since when", () => {
  const failing = said(cause("failing", ["a_host_1"]), NOW);
  assert.deepEqual([failing.number, failing.unit, failing.statement, failing.brief], ["40", "%", "2 of 5 files failed since 13:30", "2 of 5 failed since 13:30"]);

  const silent = said(cause("silent", ["a_host_1"], { since: NOW - 5400 }), NOW);
  assert.deepEqual([silent.number, silent.unit, silent.statement], ["1", "h 30 min", "since the last file at 12:30"]);

  const strange = said(cause("drifting", ["a_host_1"]), NOW);
  assert.deepEqual([strange.number, strange.unit, spaced(strange.statement)], ["9.0", "dB", "7.0 dB above usual since 13:30"]);

  assert.equal(said(cause("failing", ["a_host_1"], { files: 0, failed: 0 }), NOW).number, "\u2013");
});

test("a cause is compared with before, and with the places where all is well", () => {
  const read = (one) => compared(one).map(([name, text]) => `${name}: ${spaced(text)}`);
  assert.deepEqual(read(cause("drifting", ["a_host_1"], { before: 1.5, took: 840, others: { count: 5, now: [1.2, 1.9] } })), ["Before: 1.5 dB", "Change in 14 min: +7.5 dB", "5 others: 1.2 to 1.9 dB"]);
  assert.deepEqual(read(cause("failing", ["a_host_1"], { failures: { failed_before: 0 }, elsewhere: { group: "bern", wrong: 0, of: 2 } })), ["Before: 0 failed", "Bern: 0 of 2"]);
  assert.deepEqual(read(cause("silent", ["a_host_1"], { every: 63, missing: 66 })), ["Usually: every 63 s", "Missing: about 70 files"]);
});

test("what nobody knows is a dash and never a zero", () => {
  const read = (one) => compared(one).map(([, text]) => text);
  assert.deepEqual(read(cause("drifting", ["a_host_1"], { before: null, took: null })), ["\u2013", "\u2013"]);
  assert.deepEqual(read(cause("failing", ["a_host_1"], { failures: { failed_before: null } })), ["\u2013"]);
  assert.deepEqual(read(cause("silent", ["a_host_1"], { every: null, missing: null })), ["\u2013", "\u2013"]);
});

test("a place that is silent names every signal that stops with it", () => {
  assert.equal(namesOf(cause("silent", ["a_host_1"]), SIGNALS, FOLDERS), "Errors and 2 more");
  assert.equal(namesOf(cause("silent", ["a_host_1"]), SIGNALS.slice(0, 2), FOLDERS), "Errors, Warnings");
  assert.equal(namesOf(cause("drifting", ["a_host_1"]), SIGNALS, FOLDERS), "Errors");
});

test("a cause says where it is, and leads there", () => {
  const several = cause("failing", ["a_host_1", "a_host_3"]);
  assert.deepEqual([whereOf(several, FOLDERS), hrefOfCause(several)], ["A, 2 of 3", "#/signals?metric=errors&processor=scan"]);
  const one = cause("silent", ["b_host_1"]);
  assert.deepEqual([whereOf(one, FOLDERS), hrefOfCause(one)], ["B, Host 1", "#/signals?metric=errors&folder=b_host_1"]);
  const group = cause("silent", ["b_host_1", "b_line_1"], { scope: "group", name: "b", processor: null });
  assert.deepEqual([namesOf(group, SIGNALS, FOLDERS), whereOf(group, FOLDERS), hrefOfCause(group)], ["B", "2 of 2", "#/signals?group=b"]);
  const all = cause("silent", [...FOLDERS.keys()], { scope: "all", processor: null });
  assert.deepEqual([namesOf(all, SIGNALS, FOLDERS), whereOf(all, FOLDERS), hrefOfCause(all)], ["Everything", "5 of 5", "#/signals"]);
});

test("one cause of each kind comes before a second of the same", () => {
  const causes = [cause("silent", ["a"]), cause("failing", ["b"]), cause("failing", ["c", "d"]), cause("drifting", ["e"])];
  assert.deepEqual(inOrder(causes).map(({ kind, folders }) => `${kind} ${folders.length}`), ["drifting 1", "failing 2", "silent 1", "failing 1"]);
});

test("those with a problem come first, the others keep their order", () => assert.deepEqual(wrongFirst([1, 2, 3, 4], (n) => n % 2 === 0), [2, 4, 1, 3]));

test("a filter finds every word in any of the names", () => {
  assert.ok(fits("geneva 3", "line_3", "geneva"));
  assert.ok(!fits("geneva 4", "line_3", "geneva"));
  assert.ok(fits("", "x") && fits(undefined, "x"));
});
