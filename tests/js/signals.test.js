import assert from "node:assert/strict";
import { test } from "node:test";

import { beyond, compared, concerns, fits, full, hrefOf, hrefOfCause, inOrder, namesOf, oldTime, range, said, scaled, standing, whereOf, wrongFirst } from "../../src/visualization/static/js/signals.js";

const NOW = new Date(2026, 0, 31, 14, 0).getTime() / 1000;
const folder = (key, group, processor = "scan") => [key, { key, name: key.split("_").slice(1).join("_"), group, processor, version: "1" }];
const FOLDERS = new Map([folder("a_host_1", "a"), folder("a_host_2", "a"), folder("a_host_3", "a"), folder("b_host_1", "b"), folder("b_line_1", "b", "sound")]);
const SIGNALS = ["errors", "warnings", "lines"].map((metric) => ({ metric, processor: "scan", version: "1" })).concat({ metric: "loudness", processor: "sound", version: "1" });
const cause = (kind, folders, more = {}) => ({ kind, folders, scope: folders.length > 1 ? "kin" : "folder", processor: "scan", metric: "errors", since: NOW - 1800, failed: 2, files: 5, usual: [1, 2], values: [1.5, 9, null], kind_of_value: "number", unit: "dB", signals: SIGNALS.slice(0, kind === "silent" ? 3 : 1), ...more });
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

test("a cause names the signals it concerns, and counts those there is no room for", () => {
  assert.equal(namesOf(cause("silent", ["a_host_1"]), FOLDERS), "Errors and 2 more");
  assert.equal(namesOf(cause("silent", ["a_host_1"], { signals: SIGNALS.slice(0, 2) }), FOLDERS), "Errors, Warnings");
  assert.equal(namesOf(cause("drifting", ["a_host_1"]), FOLDERS), "Errors");
  assert.equal(namesOf(cause("silent", ["a_host_1"], { signals: [] }), FOLDERS), "Scan"); // nothing was measured there yet
});

test("a cause says where it is, and leads there", () => {
  const several = cause("failing", ["a_host_1", "a_host_3"]);
  assert.deepEqual([whereOf(several, FOLDERS), hrefOfCause(several, SIGNALS)], ["A, 2 of 3", "#/signals?metric=errors&processor=scan"]);
  const one = cause("silent", ["b_host_1"]);
  assert.deepEqual([whereOf(one, FOLDERS), hrefOfCause(one, SIGNALS)], ["B, Host 1", "#/signals?metric=errors&folder=b_host_1"]);
  const group = cause("silent", ["b_host_1", "b_line_1"], { scope: "group", name: "b", processor: null, signals: SIGNALS });
  assert.deepEqual([namesOf(group, FOLDERS), whereOf(group, FOLDERS), hrefOfCause(group, SIGNALS)], ["Errors and 3 more", "B, 2 of 2", "#/signals?group=b"]);
  const all = cause("silent", [...FOLDERS.keys()], { scope: "all", processor: null, signals: SIGNALS });
  assert.deepEqual([whereOf(all, FOLDERS), hrefOfCause(all, SIGNALS)], ["5 of 5", "#/signals"]);
});

test("on the page of a signal a cause counts the places of that signal alone", () => {
  const group = cause("silent", ["b_host_1", "b_line_1"], { scope: "group", name: "b", processor: null, signals: SIGNALS });
  assert.equal(whereOf(group, FOLDERS, SIGNALS[3]), "B, Line 1");
  const all = cause("silent", [...FOLDERS.keys()], { scope: "all", signals: SIGNALS });
  assert.equal(whereOf(all, FOLDERS, SIGNALS[0]), "4 of 4");
});

test("two versions of a processor are two signals, and a cause belongs to one of them", () => {
  const both = ["1", "2"].map((version) => ({ metric: "errors", processor: "scan", version }));
  const strange = cause("drifting", ["a_host_1", "a_host_2"], { signals: [both[1]] });
  assert.deepEqual(both.map((signal) => concerns(strange, signal)), [false, true]);
  assert.match(hrefOfCause(strange, both), /version=2/);
  assert.match(hrefOf(both[0], both), /version=1/);
  assert.doesNotMatch(hrefOf(both[0], [both[0]]), /version/);
});

test("a value is only called usual when it is", () => {
  const signal = { kind: "share", usual: [0.55, 1] };
  assert.deepEqual([standing(0.1, signal), standing(0.7, signal), standing(0.7, { kind: "share" })].map(spaced), ["45 % below usual", "as usual", ""]);
  assert.equal(standing(-25.63, { kind: "number", unit: "dB", usual: [-25.6, -20.9] }), "just below usual"); // and not 0.0 dB
});

test("a small part is never shown as none, and nearly all never as all", () => {
  const read = (value) => spaced(full(value, { kind: "share" }));
  assert.deepEqual([0, 0.004, 0.996, 1].map(read), ["0 %", "0.4 %", "99.6 %", "100 %"]);
  assert.equal(full(0.04, { kind: "number", usual: [0, 0] }), "0.04");
});

test("a value that is old says so", () => {
  const times = Array.from({ length: 13 }, (_, i) => NOW - (12 - i) * 600);
  assert.equal(oldTime([...Array(12).fill(1), 1], times), null);
  assert.equal(oldTime([...Array(6).fill(1), ...Array(7).fill(null)], times), times[5]);
  assert.equal(oldTime(Array(13).fill(null), times), null);
});

test("missing files are counted in words that fit", () => {
  const read = (missing) => compared(cause("silent", ["a_host_1"], { every: 63, missing }))[1][1];
  assert.deepEqual([0, 1, 66, null].map(read), ["none yet", "about 1 file", "about 70 files", "\u2013"]);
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
