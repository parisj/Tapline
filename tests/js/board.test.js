import assert from "node:assert/strict";
import { test } from "node:test";

import { clockTicks, condition, figuresOf, happened, linesOf, troubled } from "../../src/visualization/static/js/board.js";

test("lines and their stations stay in the order of the settings", () => {
  const found = linesOf([{ key: "a", group: "x" }, { key: "b", group: "y" }, { key: "c", group: "x" }]);
  assert.deepEqual(found.map(({ name, stations }) => [name, stations.map(({ key }) => key)]), [["x", ["a", "c"]], ["y", ["b"]]]);
});

test("without lines every station stands for itself", () => {
  assert.deepEqual(linesOf([{ name: "a", group: null }, { name: "b", group: null }]).map(({ name }) => name), ["a", "b"]);
});

test("a line says how it does in a few words", () => {
  const line = (...states) => condition(states.map((state) => ({ state, name: `seam_${state}` })));
  assert.equal(line("well", "well"), "Running");
  assert.equal(line("well", "idle"), "1 of 2 running");
  assert.equal(line("failing", "well"), "Seam failing: files fail");
  assert.equal(line("silent", "well", "silent"), "2 stations: no files");
  assert.equal(line("silent", "failing"), "All 2 stations: problems");
  assert.equal(line("silent"), "No files");
  assert.equal(line("well", "unknown"), "Unknown");
  assert.equal(line("idle"), "Not in use");
});

test("figures of a line are those of all its stations, and unknown when nobody knows them", () => {
  const found = figuresOf([{ files: 90, failures: 9, still: 0 }, { files: 10, failures: 1, still: 50 }], 100);
  assert.deepEqual(found, { files: 100, failed: 0.1, running: 0.75 });
  assert.deepEqual(figuresOf([{ files: null, failures: null, still: null }], 100), { files: null, failed: null, running: null });
});

test("a band changes where the number of stations with a problem changes", () => {
  const found = troubled([{ station: "a", since: -5, until: 30 }, { station: "b", since: 20, until: null }], 0, 100);
  assert.deepEqual(found, [{ from: 0, to: 20, stations: 1, lasts: false }, { from: 20, to: 30, stations: 2, lasts: true }, { from: 30, to: 100, stations: 1, lasts: true }]);
});

test("a station with two problems at once counts once", () => {
  const found = troubled([{ station: "a", since: 0, until: 10 }, { station: "a", since: 0, until: 10 }], 0, 100);
  assert.deepEqual(found, [{ from: 0, to: 10, stations: 1, lasts: false }]);
});

test("what began together on a line is one entry, and the newest comes first", () => {
  const one = (station, line, since, until) => ({ station, line, kind: "silent", since, until, failed: 0, files: 0 });
  const found = happened([one("a", "x", 0, 900), one("b", "x", 300, null), one("c", "y", 300, 900), one("d", "x", 5000, 6000)]);
  assert.deepEqual(found.map(({ line, stations, since, until }) => [line, stations, since, until]), [["x", ["d"], 5000, 6000], ["y", ["c"], 300, 900], ["x", ["a", "b"], 0, null]]);
});

test("the axis has round times", () => {
  const from = new Date(2026, 0, 5, 17, 23).getTime() / 1000;
  const hours = clockTicks(from, from + 6 * 3600, 6).map((time) => new Date(time * 1000));
  assert.deepEqual(hours.map((time) => [time.getHours(), time.getMinutes()]), [18, 19, 20, 21, 22, 23].map((hour) => [hour, 0]));
  assert.ok(clockTicks(from, from + 24 * 3600, 6).length <= 6);
});
