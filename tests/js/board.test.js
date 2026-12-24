import assert from "node:assert/strict";
import { test } from "node:test";

import { byGroup, condition } from "../../src/visualization/static/js/board.js";

test("stations stay in the order of the settings, by line", () => {
  const found = byGroup([{ key: "a", group: "x" }, { key: "b", group: "y" }, { key: "c", group: "x" }]);
  assert.deepEqual(found.map(([group, own]) => [group, own.map(({ key }) => key)]), [["x", ["a", "c"]], ["y", ["b"]]]);
});

test("a line says how it does in a few words", () => {
  const line = (...states) => condition(states.map((state) => ({ state })));
  assert.equal(line("well", "well"), "Running");
  assert.equal(line("well", "idle"), "1 of 2 running");
  assert.equal(line("silent", "well", "failing"), "2 of 3 with a problem");
  assert.equal(line("silent", "silent"), "All 2 with a problem");
  assert.equal(line("well", "unknown"), "Unknown");
  assert.equal(line("idle"), "Not in use");
});
