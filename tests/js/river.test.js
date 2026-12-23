import assert from "node:assert/strict";
import { test } from "node:test";

import { plan } from "../../src/visualization/static/js/river.js";

const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} is not ${b}`);

test("the width of a stream is its share of all tasks", () => {
  const { bands, total, failed } = plan([{ name: "a", completed: 74, failed: 1 }, { name: "b", completed: 25, failed: 0 }], 1000);
  assert.deepEqual([total, failed], [100, 1]);
  near(bands[0].width / bands[1].width, 3);
});

test("a tiny stream and a single failure stay visible", () => {
  const { bands, branch } = plan([{ name: "a", completed: 9999, failed: 0 }, { name: "b", completed: 0, failed: 1 }], 1000);
  assert.ok(bands[1].width >= 4);
  assert.ok(branch.width >= 4);
});

test("an idle or unknown processor is a thin line and not a stream [AC-UI-1.1]", () => {
  const { bands, branch } = plan([{ name: "a", completed: 0, failed: 0 }, { name: "b", completed: null, failed: null }], 1000);
  assert.deepEqual(bands.map(({ idle, width }) => [idle, width]), [[true, 2], [true, 2]]);
  assert.deepEqual(bands.map(({ unknown }) => unknown), [false, true]);
  assert.equal(branch, 0);
});

test("streams stay inside the drawing, however many there are", () => {
  for (const n of [1, 3, 12]) {
    const { bands, height } = plan(Array.from({ length: n }, (_, i) => ({ name: `p${i}`, completed: i, failed: 1 })), 300);
    for (const { labelY } of bands) assert.ok(labelY > 8 && labelY < height, `${n}: ${labelY} of ${height}`);
  }
});
