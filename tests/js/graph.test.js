import assert from "node:assert/strict";
import { test } from "node:test";

import { arrange, curve } from "../../src/visualization/static/js/graph.js";

const processor = (name, ...keys) => ({ name, directories: keys.map((key) => ({ key, path: `in/${key}` })) });

test("every processor has a row, and as much height as its directories need", () => {
  const { rows, height } = arrange([processor("a", "1"), processor("b", "2", "3", "4"), processor("c", "5")]);
  assert.deepEqual(rows.map(({ top }) => top), [0, 84, 84 + 120]);
  assert.equal(height, 84 + 120 + 84);
});

test("directories stand around the middle of their processor, and never on each other", () => {
  const { rows: [{ middle, directories }] } = arrange([processor("a", "1", "2", "3")]);
  const middles = directories.map((directory) => directory.middle);
  assert.equal((middles[0] + middles[2]) / 2, middle);
  assert.equal(middles[1] - middles[0], 40);
});

test("a processor without a directory still has a row", () => {
  assert.equal(arrange([processor("a")]).rows[0].directories.length, 0);
});

test("connectors leave and arrive horizontally", () => {
  assert.equal(curve(0, 10, 100, 50), "M0 10C50 10 50 50 100 50");
  assert.equal(curve(0, 10, 100, 10), "M0 10H100");
});
