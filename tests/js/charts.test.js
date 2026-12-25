import assert from "node:assert/strict";
import { test } from "node:test";

import { paths } from "../../src/visualization/static/js/charts.js";

const same = (value) => value;
const step = (time, avg, min = avg, max = avg) => ({ time, avg, min, max });
const drawn = (steps) => paths(steps, same, same);

test("a pause is not drawn as if something had been measured", () => {
  const { line, pauses } = drawn([step(0, 1), step(1, 2), step(2, null), step(3, 4)]);
  assert.equal(line, "M0.0 1.0h0L1.0 2.0h0M3.0 4.0h0");
  assert.equal(pauses, "M1.0 2.0L3.0 4.0");
});

test("the range ends where nothing was recorded", () => {
  const { band } = drawn([step(0, 2, 1, 3), step(1, 2, 1, 3), step(2, null), step(3, 5, 4, 6)]);
  assert.equal(band, "M0.0 3.0L1.0 3.0V1.0L0.0 1.0ZM3.0 6.0V4.0");
});

test("values without a range have none", () => assert.equal(drawn([step(0, 1), step(1, 2)]).band.includes("NaN"), false));
