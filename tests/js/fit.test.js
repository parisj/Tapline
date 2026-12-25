import assert from "node:assert/strict";
import { test } from "node:test";

import { rowsThatFit } from "../../src/visualization/static/js/fit.js";

test("all rows are shown when there is room for them", () => assert.equal(rowsThatFit(400, 10, 40, 40), 10));

test("otherwise there is room below them for the way to the others", () => {
  assert.equal(rowsThatFit(399, 10, 40, 40), 8);
  assert.equal(rowsThatFit(399, 400, 40, 40), 8);
});

test("a few rows are always shown", () => assert.equal(rowsThatFit(20, 10, 40, 40), 3));
