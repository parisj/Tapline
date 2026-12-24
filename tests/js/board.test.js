import assert from "node:assert/strict";
import { test } from "node:test";

import { clockTicks, condition, inRows, linesOf } from "../../src/visualization/static/js/board.js";

test("lines and their stations stay in the order of the settings", () => {
  const found = linesOf([{ key: "a", group: "x" }, { key: "b", group: "y" }, { key: "c", group: "x" }]);
  assert.deepEqual(found.map(({ name, stations }) => [name, stations.map(({ key }) => key)]), [["x", ["a", "c"]], ["y", ["b"]]]);
});

test("without lines every station stands for itself", () => {
  assert.deepEqual(linesOf([{ name: "a", group: null }, { name: "b", group: null }]).map(({ name }) => name), ["a", "b"]);
});

test("a line says how it does in a few words", () => {
  const line = (...states) => condition(states.map((state) => ({ state })));
  assert.equal(line("well", "well"), "Running");
  assert.equal(line("well", "idle"), "1 of 2 running");
  assert.equal(line("silent", "well", "failing"), "2 of 3 with a problem");
  assert.equal(line("silent", "silent"), "All 2 with a problem");
  assert.equal(line("well", "unknown"), "Unknown");
  assert.equal(line("idle"), "Not in use");
  assert.equal(line("silent"), "No files");
});

test("the axis has round times", () => {
  const from = new Date(2026, 0, 5, 17, 23).getTime() / 1000;
  const hours = clockTicks(from, from + 6 * 3600, 6).map((time) => new Date(time * 1000));
  assert.deepEqual(hours.map((time) => [time.getHours(), time.getMinutes()]), [18, 19, 20, 21, 22, 23].map((hour) => [hour, 0]));
  assert.ok(clockTicks(from, from + 24 * 3600, 6).length <= 6);
});

test("episodes whose words would cover each other get rows of their own", () => {
  const rows = (...times) => inRows(times.map(([since, until]) => ({ since, until })), 0, 100, 0.24).map(({ row }) => row);
  assert.deepEqual(rows([0, 10], [50, 60]), [0, 0]);
  assert.deepEqual(rows([0, 10], [15, 20]), [0, 1]);
  assert.deepEqual(rows([0, 60], [30, 40], [70, 80]), [0, 1, 0]);
});

test("an episode that lasts reaches to the end, and one from before begins at the edge", () => {
  const [one, late] = inRows([{ since: -50, until: null }, { since: 90, until: null }], 0, 100, 0.24);
  assert.deepEqual([one.begin, one.end, one.isLate], [0, 1, false]);
  assert.equal(late.isLate, true);
  assert.equal(inRows([{ since: -50, until: -10 }], 0, 100, 0.24).length, 0);
});
