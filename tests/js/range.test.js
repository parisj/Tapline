import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { withRange } from "../../src/visualization/static/js/range.js";

let storage;
beforeEach(() => {
  const kept = new Map();
  storage = { getItem: (key) => kept.get(key) ?? null, setItem: (key, value) => kept.set(key, value) };
});

test("a range that was chosen once holds on the other pages", () => {
  assert.equal(withRange({}, "files", storage).range, "1h");
  assert.equal(withRange({ range: "6h" }, "control", storage).range, "6h");
  assert.equal(withRange({ processor: "blob" }, "processors", storage).range, "6h");
});

test("all is for the values of a signal only and is not carried on", () => {
  withRange({ range: "24h" }, "control", storage);
  assert.equal(withRange({ range: "all", tab: "values" }, "signals", storage).range, "all");
  assert.equal(withRange({}, "control", storage).range, "24h");
  assert.equal(withRange({ range: "all" }, "control", storage).range, "24h");
});

test("a range nobody knows is not used", () => {
  assert.equal(withRange({ range: "constructor" }, "files", storage).range, "1h");
});

test("the control center and the signals begin with six hours, until somebody chooses", () => {
  assert.equal(withRange({}, "control", storage).range, "6h");
  assert.equal(withRange({}, "signals", storage).range, "6h");
  assert.equal(withRange({}, "processors", storage).range, "1h");
  withRange({ range: "24h" }, "signals", storage);
  assert.equal(withRange({}, "control", storage).range, "24h");
});
