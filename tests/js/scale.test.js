import assert from "node:assert/strict";
import { test } from "node:test";

import { density, extent, linear, ticks } from "../../src/visualization/static/js/scale.js";

test("ticks are round numbers that cover the data", () => {
  assert.deepEqual(ticks(0, 9.2, 4), [0, 5, 10]);
  assert.deepEqual(ticks(0, 100, 4), [0, 50, 100]);
  assert.deepEqual(ticks(-0.3, 0.3, 4), [-0.4, -0.2, 0, 0.2, 0.4]);
});

test("what is counted has no half steps", () => {
  assert.deepEqual(ticks(0, 2, 4, 1), [0, 1, 2, 3, 4]);
  assert.deepEqual(ticks(0, 90, 4, 1), [0, 50, 100]);
});

test("a flat series still gets an axis", () => {
  assert.deepEqual(ticks(0, 0, 4), [0, 1]);
  const flat = ticks(5, 5, 4);
  assert.ok(flat[0] < 5 && flat.at(-1) > 5);
});

test("linear maps the ends of the domain to the ends of the range", () => {
  const scale = linear([10, 20], [0, 200]);
  assert.equal(scale(10), 0);
  assert.equal(scale(15), 100);
  assert.equal(scale(20), 200);
});

test("density keeps zero apart from the lowest value", () => {
  assert.equal(density(0, 8), 0);
  assert.ok(density(1, 8) >= 0.15);
  assert.equal(density(8, 8), 1);
});

test("extent copes with gaps and with very many values", () => {
  assert.deepEqual(extent([3, null, -1]), [-1, 3]);
  assert.deepEqual(extent([]), [0, 0]);
  assert.deepEqual(extent(Array.from({ length: 300_000 }, (_, i) => i)), [0, 299_999]);
});
