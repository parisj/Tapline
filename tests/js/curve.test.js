import assert from "node:assert/strict";
import { test } from "node:test";

import { bounds, pieces } from "../../src/visualization/static/js/curve.js";
import { clockTicks } from "../../src/visualization/static/js/timeline.js";

const same = (value) => value;

test("the usual range is always in sight, also when every value is far from it", () => {
  assert.deepEqual(bounds([50, null, 60], [1, 2]), [1, 60]);
  assert.deepEqual(bounds([5, 5], null), [4, 6]);
  assert.deepEqual(bounds([null], null), [0, 1]);
});

test("a short pause is bridged, and a long one stays open", () => {
  assert.deepEqual(pieces([1, null, null, 2, null, null, null, 3], same, same), [[[0, 1], [3, 2]], [[7, 3]]]);
  assert.deepEqual(pieces([null, null], same, same), []);
});

test("the axis has round times, and never more than fit", () => {
  const day = Date.UTC(2026, 0, 31) / 1000 + new Date(Date.UTC(2026, 0, 31)).getTimezoneOffset() * 60;
  const found = clockTicks(day + 60, day + 6 * 3600 + 60, 4);
  assert.deepEqual(found.map((time) => (time - day) / 3600), [2, 4, 6]);
});
