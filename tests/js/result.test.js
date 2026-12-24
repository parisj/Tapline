import assert from "node:assert/strict";
import test from "node:test";

import { facts } from "../../src/visualization/static/js/result.js";

test("a report is read as names and values", () => {
  const { rows, isWhole } = facts({ blobs: 18, passed: true, size: { mean: 21.8 }, note: null, box: [1, 2] });
  assert.deepEqual(rows, [["blobs", "18"], ["passed", "yes"], ["size.mean", "21.8"], ["note", "–"], ["box", "1, 2"]]);
  assert.equal(isWhole, true);
});

test("what is long is counted, and the reader learns that there is more", () => {
  const { rows, isWhole } = facts({ values: Array.from({ length: 500 }, (_, i) => i) });
  assert.deepEqual(rows, [["values", "500 entries"]]);
  assert.equal(isWhole, false);
  assert.equal(facts(Object.fromEntries(Array.from({ length: 41 }, (_, i) => [`n${i}`, i]))).isWhole, false);
});

test("a report that is a single value or an empty list is shown too", () => {
  assert.deepEqual(facts(5).rows, [["", "5"]]);
  assert.deepEqual(facts({ found: [] }).rows, [["found", "none"]]);
});
