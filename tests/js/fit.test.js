import assert from "node:assert/strict";
import { test } from "node:test";

import { shareOut } from "../../src/visualization/static/js/fit.js";

test("rows share the height there is, between a least and a most", () => {
  assert.deepEqual(shareOut(700, 6, true), { row: 72, table: 468 });
  assert.equal(shareOut(500, 6, true).row, 55);
  assert.equal(shareOut(420, 6, true).row, 46);
});

test("the table never takes the room of what happened", () => {
  for (const lines of [3, 6, 12, 60]) assert.ok(shareOut(600, lines, true).table <= 600 - 130);
});

test("without anything that happened the table may take all", () => assert.equal(shareOut(600, 60, false).table, 600));
