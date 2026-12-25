import assert from "node:assert/strict";
import { test } from "node:test";

import { known, matching, ordered } from "../../src/visualization/static/js/search.js";

const entries = [{ name: "Overview" }, { name: "min_threshold", more: "Lowest grey level blob_detection" }, { name: "threshold", more: "Edges edge_detection" }];
const names = (text) => matching(entries, text).map(({ name }) => name);

test("every word has to be there, in the name or in what is said about it", () => {
  assert.deepEqual(names("grey blob"), ["min_threshold"]);
  assert.deepEqual(names("grey edge"), []);
  assert.deepEqual(names(""), ["Overview", "min_threshold", "threshold"]);
});

test("a name that begins with the text comes first", () => {
  assert.deepEqual(names("thresh"), ["threshold", "min_threshold"]);
});

test("a group with a name that begins with the text comes before one that only mentions it", () => {
  const groups = [["Pages", []], ["Settings", [{ name: "min_blob_count" }]], ["Signals", [{ name: "blob_count" }]]];
  assert.deepEqual(ordered(groups, "blob_c").map(([name]) => name), ["Signals", "Settings"]);
  assert.deepEqual(ordered(groups, "").map(([name]) => name), ["Settings", "Signals"]);
});

test("processors, settings, signals and places lead to their place", () => {
  const groups = Object.fromEntries(
    known([], {
      processors: [{ name: "blobs", folders: [{}] }, { name: "unused", folders: [] }],
      folders: [{ processor: "blobs", path: "input/a", settings: [{ name: "low", meaning: "Lowest" }] }],
      signals: [{ metric: "count", processor: "blobs" }],
      places: [{ key: "a", name: "a", path: "input/a", processor: "blobs" }, { key: "b_1", name: "line_1", group: "b", path: "input/b/line_1", processor: "blobs" }],
    }),
  );
  assert.deepEqual(groups.Processors.map(({ href }) => href), ["#/processors?processor=blobs"]);
  assert.equal(groups.Settings[0].href, "#/processors?processor=blobs&tab=settings");
  assert.equal(groups.Signals[0].href, "#/signals?metric=count&processor=blobs");
  assert.deepEqual([groups.Places[1].name, groups.Places[1].note, groups.Places[1].href], ["Line 1", "B", "#/signals?folder=b_1"]);
});

test("a name is found as it is read and as it is written in the code", () => {
  const entries = [{ name: "Edge density" }, { name: "Blob count", more: "blob_count blob_detection" }];
  for (const text of ["blob_count", "Blob count", "blob_det"]) assert.deepEqual(matching(entries, text), [entries[1]]);
});
