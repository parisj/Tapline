import assert from "node:assert/strict";
import { test } from "node:test";

import { usesOf } from "../../src/visualization/static/js/views/connections.js";

const station = (key, processor) => ({ key, processor });

test("a line has one place for every processor, also for those it does not use", () => {
  const found = usesOf([station("a", "edges"), station("b", "edges"), station("c", "blobs")], ["blobs", "shapes", "edges"]);
  assert.deepEqual(found.map((some) => some.map(({ key }) => key)), [["c"], [], ["a", "b"]]);
});
