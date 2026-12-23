import assert from "node:assert/strict";
import { test } from "node:test";

import { hint, read } from "../../src/visualization/static/js/settingsform.js";
import { sentence } from "../../src/visualization/static/js/log.js";

test("what was typed becomes a value of the right type", () => {
  assert.equal(read(" 250 ", { kind: "whole" }), 250);
  assert.equal(read("0.5", { kind: "number" }), 0.5);
  assert.equal(read("false", { kind: "boolean" }), false);
  assert.equal(read("auto", { kind: "whole", words: ["auto"] }), "auto");
  assert.equal(read("12", { kind: "text" }), "12");
  assert.deepEqual(read(".png,  .jpg", { kind: "list" }), [".png", ".jpg"]);
});

test("what is no number is sent as it is, so that the server can say what is wrong", () => {
  for (const typed of ["", "big", "1,5", "Infinity", "NaN"]) assert.equal(read(typed, { kind: "number" }), typed);
});

test("the hint names the default and what is allowed", () => {
  assert.equal(hint(100, { low: 0, high: null, words: [] }), "Default 100. At least 0");
  assert.equal(hint(null, { low: 1, high: 256, words: ["auto"] }), "1 to 256, or auto");
  assert.equal(hint("otsu", { low: null, high: null, words: [] }), "Default otsu");
});

test("every entry of the log has a text", () => {
  assert.equal(sentence({ action: "role_changed", subject: "eve", before: "viewer", after: "admin" }), "Changed the role of eve from Viewer to Administrator");
  assert.equal(sentence({ action: "sign_in_failed", subject: null }), "Failed to sign in with a name that does not exist");
  assert.equal(sentence({ action: "something_new", subject: "x" }), "something_new x");
});
