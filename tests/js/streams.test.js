import assert from "node:assert/strict";
import { test } from "node:test";

import { setStreams, streamOf } from "../../src/visualization/static/js/streams.js";

test("a processor keeps the colour of its place, and the ninth shares a grey", () => {
  setStreams(Array.from({ length: 9 }, (_, i) => `p${i}`));
  assert.equal(streamOf("p0"), "stream-1");
  assert.equal(streamOf("p7"), "stream-8");
  assert.equal(streamOf("p8"), "stream-other");
  assert.equal(streamOf("gone"), "stream-other");
});
