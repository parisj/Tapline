import assert from "node:assert/strict";
import { test } from "node:test";

import { filesPerStep, highest } from "../../src/visualization/static/js/activity.js";

test("rates per minute become whole files per step", () => {
  assert.deepEqual(filesPerStep([1.5, 0], [0.5, 0], 120), [{ completed: 3, failed: 1 }, { completed: 0, failed: 0 }]);
});

test("a step nobody recorded stays unknown, and is not a step without files", () => {
  assert.deepEqual(filesPerStep([null, 0], undefined, 60), [null, { completed: 0, failed: 0 }]);
});

test("all rows share the highest bar", () => {
  const rows = [filesPerStep([2, null], [1, null], 60), filesPerStep([7, 0], undefined, 60)];
  assert.equal(highest(rows), 7);
  assert.equal(highest([]), 1);
});

test("failures nobody could count are unknown, not zero", () => {
  assert.deepEqual(filesPerStep([2, 1], [null, 0], 60), [{ completed: 2, failed: null }, { completed: 1, failed: 0 }]);
  assert.equal(highest([filesPerStep([2], [null], 60)]), 2);
});
