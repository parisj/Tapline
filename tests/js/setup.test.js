import assert from "node:assert/strict";
import { test } from "node:test";

import { changed, written } from "../../src/visualization/static/js/setup.js";

test("a value is shown as it is written in the file", () => {
  assert.equal(written(50000), "50000");
  assert.equal(written(false), "false");
  assert.equal(written([".png", ".jpg"]), ".png, .jpg");
  assert.equal(written(""), '""');
  assert.equal(written(null), "–");
});

test("only values with another default count as changed", () => {
  const settings = [
    { name: "a", value: 1, default: 1 },
    { name: "b", value: 0, default: 1 },
    { name: "c", value: 5, default: null },
  ];
  assert.deepEqual(changed(settings).map(({ name }) => name), ["b"]);
});
