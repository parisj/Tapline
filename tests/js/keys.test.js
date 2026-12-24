import assert from "node:assert/strict";
import { test } from "node:test";

import { meaning } from "../../src/visualization/static/js/keys.js";

test("search opens from everywhere, also out of a field", () => {
  assert.equal(meaning({ key: "k", metaKey: true }, true), "search");
  assert.equal(meaning({ key: "K", ctrlKey: true }, false), "search");
  assert.equal(meaning({ key: "/" }, false), "search");
});

test("what is typed into a field stays there", () => {
  for (const key of ["/", "j", "k", "ArrowDown", "ArrowUp"]) assert.equal(meaning({ key }, true), null);
  assert.equal(meaning({ key: "Escape" }, true), "leave");
});

test("arrows and j and k go from file to file", () => {
  assert.deepEqual(["ArrowDown", "j", "ArrowUp", "k"].map((key) => meaning({ key }, false)), [1, 1, -1, -1]);
  assert.equal(meaning({ key: "ArrowDown", shiftKey: true }, false), null);
  assert.equal(meaning({ key: "j", ctrlKey: true }, false), null);
});
