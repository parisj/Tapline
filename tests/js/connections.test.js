import assert from "node:assert/strict";
import { test } from "node:test";

import { connectedTo, connections } from "../../src/visualization/static/js/views/connections.js";

const station = (key, processor, state = "well") => ({ key, processor, state });
const line = { key: "weld", stations: [station("a", "edges"), station("b", "edges", "silent"), station("c", "blobs")] };

test("a closed line has one connection for each processor, and says for how many folders", () => {
  assert.deepEqual(connections([line], () => false), [
    { from: "line weld", to: "processor edges", folders: 2, states: ["well", "silent"] },
    { from: "line weld", to: "processor blobs", folders: 1, states: ["well"] },
  ]);
});

test("an open line has one connection for each folder", () => {
  assert.deepEqual(connections([line], () => true).map(({ from, to }) => [from, to]), [["folder a", "processor edges"], ["folder b", "processor edges"], ["folder c", "processor blobs"]]);
});

test("a place is connected with what comes before and after it, and not with its neighbours", () => {
  const all = [{ from: "a", to: "x" }, { from: "b", to: "x" }, { from: "b", to: "y" }, { from: "x", to: "m" }, { from: "y", to: "n" }];
  assert.deepEqual([...connectedTo("x", all)].sort(), ["a", "b", "m", "x"]);
  assert.deepEqual([...connectedTo("a", all)].sort(), ["a", "m", "x"]);
  assert.deepEqual([...connectedTo("n", all)].sort(), ["b", "n", "y"]);
});
