import assert from "node:assert/strict";
import { test } from "node:test";

import { figure, fits, range, together, told, wrongFirst } from "../../src/visualization/static/js/signals.js";

const folder = (key, group, processor = "scan") => [key, { key, name: key.split("_").slice(1).join("_"), group, processor }];
const FOLDERS = new Map([folder("a_host_1", "a"), folder("a_host_2", "a"), folder("a_host_3", "a"), folder("b_host_1", "b"), folder("b_line_1", "b", "sound")]);
const cause = (kind, folders, more = {}) => ({ kind, folders, scope: folders.length > 1 ? "kin" : "folder", processor: "scan", metric: "errors", since: Date.now() / 1000 - 1800, failed: 2, files: 5, usual: [1, 2], value: 9, ...more });

test("a value is read with its unit, and has as many digits as its usual range", () => {
  assert.equal(figure(-24.26, { kind: "number", unit: "dB", usual: [-26, -21] }), "\u221224.3 dB");
  assert.equal(figure(2.4, { kind: "number", unit: "mm/s", usual: [2.2, 2.6] }), "2.40 mm/s");
  assert.equal(figure(0.926, { kind: "share" }), "92.6 %");
  assert.equal(figure(0.61, { kind: "names", name: "half_open" }), "61 % half open");
  assert.equal(figure(null, { kind: "number" }), "\u2013");
});

test("a range has as many digits as it takes to tell its ends apart", () => {
  assert.equal(range([0.0914, 0.2204], { kind: "number" }), "0.09 to 0.22");
  assert.equal(range([89.5, 219.9], { kind: "number" }), "90 to 220");
  assert.equal(range([0.95, 0.99], { kind: "share" }), "95 to 99");
  assert.equal(range(null, { kind: "number" }), "\u2013");
});

test("a cause says what, how much and where, and leads there", () => {
  const several = told(cause("failing", ["a_host_1", "a_host_3"], { reason: "no text" }), FOLDERS);
  assert.deepEqual([several.figure, several.of, several.name, several.where, several.why], ["40 %", "files failed", "Errors", "A, 2 of 3", "no text"]);
  assert.equal(several.href, "#/signals?metric=errors&processor=scan&group=a");

  const one = told(cause("silent", ["b_host_1"]), FOLDERS);
  assert.deepEqual([one.figure, one.where, one.href], ["30 min", "B, Host 1", "#/signals?folder=b_host_1"]);

  const strange = told(cause("drifting", ["b_host_1"]), FOLDERS);
  assert.deepEqual([strange.figure, strange.of], ["9.0", "usually 1.0 to 2.0"]);
  assert.equal(strange.href, "#/signals?metric=errors&folder=b_host_1");
});

test("what has several processors is named after what it has in common", () => {
  const group = told(cause("silent", ["b_host_1", "b_line_1"], { scope: "group", name: "b", processor: null }), FOLDERS);
  assert.deepEqual([group.name, group.where, group.href], ["B", "2 of 2", "#/signals?group=b"]);
  const all = told(cause("silent", [...FOLDERS.keys()], { scope: "all", processor: null }), FOLDERS);
  assert.deepEqual([all.name, all.where, all.href], ["Everything", "5 of 5", "#/signals"]);
});

test("those with a problem come first, the others keep their order", () => assert.deepEqual(wrongFirst([1, 2, 3, 4], (n) => n % 2 === 0), [2, 4, 1, 3]));

test("folders are joined without making up what is unknown", () => {
  const rows = [
    { value: 1, usual: [0, 2], values: [1, null, null], since: 50 },
    { value: 3, usual: null, values: [3, 5, null], since: null },
  ];
  assert.deepEqual(together(rows), { value: 2, usual: [0, 2], values: [2, 5, null], since: 50 });
});

test("a filter finds every word in any of the names", () => {
  assert.ok(fits("geneva 3", "line_3", "geneva"));
  assert.ok(!fits("geneva 4", "line_3", "geneva"));
  assert.ok(fits("", "x") && fits(undefined, "x"));
});
