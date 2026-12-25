import assert from "node:assert/strict";
import { test } from "node:test";

import { isPicture, outline } from "../../src/visualization/static/js/drawing.js";

test("what has no ending may still be a picture", () => {
  assert.deepEqual(["a.PNG", "a.tiff", "a", null, "a.csv", "a.b.wav"].map(isPicture), [true, true, true, true, false, false]);
});

test("a course is a line, and a sound is a body with a lower and an upper edge", () => {
  assert.deepEqual(outline([[1, 1], [2, 2]], [100, 136]), { d: "M0.0 118.0L100.0 18.0", isLine: true });
  assert.deepEqual(outline([[-1, 1], [0, 1]], [100, 136]), { d: "M0.0 18.0L100.0 18.0L100.0 68.0L0.0 118.0Z", isLine: false });
});
