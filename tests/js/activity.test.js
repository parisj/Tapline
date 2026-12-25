import assert from "node:assert/strict";
import { test } from "node:test";

import { filesPerStep } from "../../src/visualization/static/js/activity.js";

test("rates per minute become whole files per step", () => {
  assert.deepEqual(filesPerStep([1.5, 0], [0.5, 0], 120), [{ completed: 3, failed: 1 }, { completed: 0, failed: 0 }]);
});

test("a step nobody recorded stays unknown, and is not a step without files", () => {
  assert.deepEqual(filesPerStep([null, 0], undefined, 60), [null, { completed: 0, failed: 0 }]);
});

test("failures nobody could count are unknown, not zero", () => {
  assert.deepEqual(filesPerStep([2, 1], [null, 0], 60), [{ completed: 2, failed: null }, { completed: 1, failed: 0 }]);
});
