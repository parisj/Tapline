import assert from "node:assert/strict";
import { test } from "node:test";

import { density, fromPlotly, linear, ticks } from "../../src/visualization/static/js/scale.js";

test("ticks are round numbers that cover the data", () => {
  assert.deepEqual(ticks(0, 9.2, 4), [0, 5, 10]);
  assert.deepEqual(ticks(0, 100, 4), [0, 50, 100]);
  assert.deepEqual(ticks(-0.3, 0.3, 4), [-0.4, -0.2, 0, 0.2, 0.4]);
});

test("a flat series still gets an axis", () => {
  assert.deepEqual(ticks(0, 0, 4), [0, 1]);
  const flat = ticks(5, 5, 4);
  assert.ok(flat[0] < 5 && flat.at(-1) > 5);
});

test("linear maps the ends of the domain to the ends of the range", () => {
  const scale = linear([10, 20], [0, 200]);
  assert.equal(scale(10), 0);
  assert.equal(scale(15), 100);
  assert.equal(scale(20), 200);
});

test("density keeps zero apart from the lowest value", () => {
  assert.equal(density(0, 8), 0);
  assert.ok(density(1, 8) >= 0.15);
  assert.equal(density(8, 8), 1);
});

test("a stored histogram becomes bars", () => {
  const chart = fromPlotly({ data: [{ type: "bar", x: [0.5, 1.5], y: [3, 4] }], layout: { title: "score" } });
  assert.deepEqual(chart, { kind: "bars", labels: [0.5, 1.5], values: [3, 4] });
});

test("a stored scatter plot keeps its points and its ellipse", () => {
  const chart = fromPlotly({
    data: [
      { type: "scatter", mode: "markers", x: [1, 2], y: [3, 4], name: "Data Points" },
      { type: "scatter", mode: "lines", x: [0, 1, 0], y: [0, 1, 0], name: "95% Confidence Ellipse" },
      { type: "scatter", mode: "markers", x: [1.5], y: [3.5], name: "Center" },
    ],
  });
  assert.deepEqual(chart, { kind: "scatter", points: [[1, 3], [2, 4]], outline: [[0, 0], [1, 1], [0, 0]] });
});

test("a stored density map becomes a heat map", () => {
  const chart = fromPlotly({ data: [{ type: "heatmap", z: [[0, 1]], x: [0, 1, 2], y: [0, 1] }] });
  assert.deepEqual(chart, { kind: "heatmap", rows: [[0, 1]], x: [0, 1, 2], y: [0, 1] });
});

test("an unknown chart type is reported as such", () => assert.equal(fromPlotly({ data: [{ type: "pie" }] }), null));
