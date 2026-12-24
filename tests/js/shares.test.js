import assert from "node:assert/strict";
import { test } from "node:test";

import { ranked, total } from "../../src/visualization/static/js/shares.js";

test("the most frequent categories come first and the others are added up", () => {
  const found = { a: 1, b: 5, c: 3, d: 2 };
  assert.deepEqual(ranked(found, 2), [["b", 5], ["c", 3], ["2 others", 3]]);
  assert.equal(total(found), 11);
});

test("nothing is called others when everything fits", () => assert.deepEqual(ranked({ a: 1 }, 2), [["a", 1]]));
