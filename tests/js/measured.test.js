import assert from "node:assert/strict";
import { test } from "node:test";

import { leading, newestOf, stepsOf } from "../../src/visualization/static/js/measured.js";

const metric = (metric_name, aggregation_types, avg = null, processor_name = "a") => ({ metric_name, aggregation_types, avg, processor_name });

test("a number stands for a processor before a share, and a share before categories", () => {
  const all = [metric("area", ["TALLY"]), metric("in_focus", ["TALLY", "RATE"], 0.9), metric("sharpness", ["STATS"], 120), metric("count", ["STATS"], 3, "b")];
  assert.equal(leading(all, "a").metric_name, "sharpness");
  assert.equal(leading(all.slice(0, 2), "a").metric_name, "in_focus");
  assert.equal(leading(all.slice(0, 1), "a").metric_name, "area");
});

test("places cannot stand for a processor", () => assert.equal(leading([metric("centroid", ["DENSITY_MAP"])], "a"), undefined));

test("a share has no range", () => {
  const trend = [{ time: 1, avg: 0.5, min: 0, max: 1 }];
  assert.deepEqual(stepsOf({ ...metric("ok", ["RATE"], 0.5), trend }), [{ time: 1, avg: 0.5, min: 0.5, max: 0.5 }]);
});

test("the newest value is the last one that is known", () => assert.equal(newestOf([{ avg: 1 }, { avg: 2 }, { avg: null }]).avg, 2));
