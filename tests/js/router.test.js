import assert from "node:assert/strict";
import { test } from "node:test";

import { address, parse } from "../../src/visualization/static/js/router.js";

test("an address names a page and its state", () => {
  assert.deepEqual(parse("#/files?processor=blob&file=ab12"), {
    page: "files",
    params: { processor: "blob", file: "ab12" },
  });
  assert.equal(address("files", { processor: "blob", file: "" }), "#/files?processor=blob");
  assert.equal(address("overview"), "#/overview");
});

test("addresses of version 0.1.0 still work", () => {
  const moved = {
    "#dashboard": "overview",
    "#metrics": "metrics",
    "#algorithms": "processors",
    "#pipelines": "processors",
    "#artifacts-browser": "files",
    "#health": "system",
    "#storage": "system",
  };
  for (const [old, page] of Object.entries(moved)) assert.equal(parse(old).page, page);
});

test("links to tasks and to ranges in minutes still work", () => {
  assert.deepEqual(parse("#/tasks?processor=blob&task=ab12"), { page: "files", params: { processor: "blob", file: "ab12" } });
  assert.deepEqual(parse("#/metrics?range=1440").params, { range: "24h" });
  assert.deepEqual(parse("#/metrics?range=6h").params, { range: "6h" });
});

test("an unknown or empty address opens the overview", () => {
  for (const hash of ["", "#", "#/nope", "#/constructor"]) assert.equal(parse(hash).page, "overview");
});

test("special characters survive the round trip", () => {
  const params = { metric: "a&b=c d/ü" };
  assert.deepEqual(parse(address("metrics", params)).params, params);
});
