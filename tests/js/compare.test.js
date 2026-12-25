import assert from "node:assert/strict";
import { test } from "node:test";

import { distance, scaleOf } from "../../src/visualization/static/js/compare.js";

const group = (types, ...stations) => ({ aggregation_types: types, stations: stations.map(([min, mean, max]) => ({ min, mean, max })) });

test("all groups share one scale", () => {
  const scale = scaleOf([group(["STATS"], [10, 20, 30]), group(["STATS"], [100, 150, 200])]);
  assert.ok(scale[0] <= 10 && scale.at(-1) >= 200);
});

test("shares are compared from none to all", () => assert.deepEqual(scaleOf([group(["RATE"], [0, 0.9, 1])]), [0, 0.25, 0.5, 0.75, 1]));

test("categories have no scale", () => assert.equal(scaleOf([group(["TALLY"], [null, null, null])]), null));

test("a distance is a share of the median", () => {
  assert.equal(distance(160, 100), "+60 %");
  assert.equal(distance(65, 100), "\u221235 %");
  assert.equal(distance(103, 100), "+3 %");
  assert.equal(distance(100.1, 100), "0 %");
  assert.equal(distance(5, 0), null);
  assert.equal(distance(null, 5), null);
});
