import assert from "node:assert/strict";
import { test } from "node:test";

import { problems, said } from "../../src/visualization/static/js/attention.js";
import { headline } from "../../src/visualization/static/js/views/overview.js";

const failing = { kind: "failing", scope: "station", name: "seam_3", stations: ["a"], failed: 1, files: 2, reason: "too dark" };

test("what stops everything comes before single stations", () => {
  const found = problems({ attention: [failing], load: { waiting: 90, behind_minutes: 8 } }, [{ name: "Kafka", state: "down" }, { name: "Storage", state: "up" }]);
  assert.deepEqual(found.map(({ kind }) => kind), ["service", "behind", "failing"]);
});

test("a problem says where, what and why", () => {
  assert.deepEqual(said(failing), ["Seam 3", "1 of 2 files failed", "too dark"]);
  assert.deepEqual(said({ kind: "silent", scope: "all", name: null, stations: [] }), ["The facility", "No files"]);
});

test("that all stations run is only said when it is known", () => {
  const all = (...files) => ({ available: true, stations: files.map((n) => ({ files: n })) });
  assert.equal(headline(all(3, 0), []), "All 2 stations are running");
  assert.equal(headline(all(null), []), "Overview");
  assert.equal(headline({ ...all(3), available: false }, []), "Overview");
  assert.equal(headline(all(), []), "Overview");
});
