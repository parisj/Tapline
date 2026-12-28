import assert from "node:assert/strict";
import { test } from "node:test";

import { shareOut } from "../../src/visualization/static/js/calm.js";
import { rowsOf } from "../../src/visualization/static/js/evidence.js";
import { arranged, othersOf } from "../../src/visualization/static/js/places.js";
import { shares } from "../../src/visualization/static/js/signalpage.js";
import { hours, joined, path, scaleOf } from "../../src/visualization/static/js/plot.js";

test("a line is open where nothing was measured", () => assert.equal(path([[0, 1], [1, 2], null, [3, 4]]), "M0 1L1 2M3 4"));

test("a short pause is bridged, and a long one stays open", () => {
  const every = [[0, 0], null, [2, 0], null, [4, 0], null, null, null, null, [9, 0]];
  assert.deepEqual(joined(every), [[0, 0], [2, 0], [4, 0], null, [9, 0]]);
  assert.deepEqual(joined([null, null]), []);
});

test("a scale has round values and only as many digits as it takes", () => {
  assert.deepEqual(scaleOf(-34.4, -20, 3), { values: [-30, -25, -20], digits: 0 });
  assert.deepEqual(scaleOf(0.08, 0.24, 4), { values: [0.1, 0.15, 0.2], digits: 2 });
});

test("the axis of time names full hours only", () => {
  const start = new Date(2026, 0, 31, 7, 20).getTime() / 1000;
  assert.deepEqual(hours(start, start + 6 * 3600, 2).map((time) => new Date(time * 1000).getHours()), [8, 10, 12]);
});

test("a list takes the height there is, and leads to those that do not fit", () => {
  assert.deepEqual(shareOut(700, 7), { shown: 7, height: 100 });
  assert.deepEqual(shareOut(2000, 7), { shown: 7, height: 100 });
  assert.deepEqual(shareOut(400, 30), { shown: 9, height: 40 });
  assert.deepEqual(shareOut(800, 30, 3, { least: 72, most: 200 }), { shown: 30, height: 80 });
});

test("the broken line of a file is marked by its number", () => {
  const text = { kind: "text", lines: ["one", "two"], first: 4, mark: 5 };
  assert.deepEqual(rowsOf(text).map(({ number, isWrong }) => [number, isWrong]), [[4, false], [5, true]]);
  const table = { kind: "table", columns: ["time", "a"], rows: [["1", ""], ["2", "x"]], first: 1, mark: 1 };
  assert.deepEqual(rowsOf(table).map((row) => [row.number, row.text, Boolean(row.isWrong)]), [["", "time   a", false], [1, "1      \u2013", true], [2, "2      x", false]]);
});

const place = (folder, value, isWrong = false) => ({ folder, value, usual: [0, 2], isWrong });
const NAMES = new Map(["a", "b", "c", "d"].map((key) => [key, { name: key, group: null }]));

test("places stand by name, and when they do not all fit the ones that are furthest off come first", () => {
  const rows = [place("d", 1), place("c", 1.9), place("b", 1.1), place("a", 9, true)];
  const names = (some) => some.map(({ folder }) => folder).join("");
  assert.deepEqual(arranged(rows, NAMES, 4).map(names), ["abcd", ""]);
  assert.deepEqual(arranged(rows, NAMES, 3).map(names), ["ac", "bd"]);
});

test("a few places are a line each, and many the area most of them are in", () => {
  const rows = (many) => Array.from({ length: many }, (_, i) => ({ values: [i, null] }));
  const few = othersOf(rows(3));
  assert.deepEqual([few.count, few.now, few.lines.length, few.low.length], [3, [0, 2], 3, 0]);
  const crowd = othersOf(rows(21));
  assert.deepEqual([crowd.lines.length, crowd.low, crowd.high, crowd.middle], [0, [2, null], [18, null], [10, null]]);
});

test("of many groups those with a problem are named, and the others counted together", () => {
  const group = (name, wrong, of) => [name, Array.from({ length: of }, (_, i) => ({ isWrong: i < wrong }))];
  assert.deepEqual(shares([group("a", 0, 5), group("b", 2, 4)]), [["B", 2, 4], ["A", 0, 5]]);
  const many = ["a", "b", "c", "d", "e"].map((name) => group(name, name === "d" ? 1 : 0, 3));
  assert.deepEqual(shares(many), [["D", 1, 3], ["4 other groups", 0, 12]]);
});
