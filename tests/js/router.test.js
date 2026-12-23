import assert from "node:assert/strict";
import { test } from "node:test";

import { address, parse } from "../../src/visualization/static/js/router.js";

test("an address names a page and its state [AC-UI-2.1]", () => {
  assert.deepEqual(parse("#/tasks?processor=blob&task=ab12"), {
    page: "tasks",
    params: { processor: "blob", task: "ab12" },
  });
  assert.equal(address("tasks", { processor: "blob", task: "" }), "#/tasks?processor=blob");
  assert.equal(address("overview"), "#/overview");
});

test("addresses of version 0.1.0 still work [AC-UI-2.1]", () => {
  const moved = {
    "#dashboard": "overview",
    "#metrics": "metrics",
    "#algorithms": "processors",
    "#pipelines": "processors",
    "#artifacts-browser": "tasks",
    "#health": "system",
    "#storage": "system",
  };
  for (const [old, page] of Object.entries(moved)) assert.equal(parse(old).page, page);
});

test("an unknown or empty address opens the overview", () => {
  for (const hash of ["", "#", "#/nope", "#/constructor"]) assert.equal(parse(hash).page, "overview");
});

test("special characters survive the round trip", () => {
  const params = { metric: "a&b=c d/ü" };
  assert.deepEqual(parse(address("metrics", params)).params, params);
});
