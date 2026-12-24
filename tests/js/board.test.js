import assert from "node:assert/strict";
import { test } from "node:test";

import { condition, linesOf, shapes, together } from "../../src/visualization/static/js/board.js";

test("lines and their stations stay in the order of the settings", () => {
  const found = linesOf([{ key: "a", group: "x" }, { key: "b", group: "y" }, { key: "c", group: "x" }]);
  assert.deepEqual(found.map(({ name, stations }) => [name, stations.map(({ key }) => key)]), [["x", ["a", "c"]], ["y", ["b"]]]);
});

test("without lines every station stands for itself", () => {
  assert.deepEqual(linesOf([{ name: "a", group: null }, { name: "b", group: null }]).map(({ name }) => name), ["a", "b"]);
});

test("failures stand on top of what was finished", () => {
  const { done, failed } = shapes({ completed: [2, 0, null], failed: [2, 0, null] });
  assert.equal(done, "M0 100.0V50.0h.7V100.0Z");
  assert.equal(failed, "M0 50.0V0.0h.7V50.0Z");
});

test("all stations together are unknown only where all are", () => {
  const found = together([{ completed: [1, null, null], failed: [0, null, null] }, { completed: [2, 5, null], failed: [1, 0, null] }]);
  assert.deepEqual(found, { completed: [3, 5, null], failed: [1, 0, null] });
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
