import assert from "node:assert/strict";
import { before, test } from "node:test";

let entriesOf, fitting, routesOf;

// The page makes its field when it is loaded, and here is no browser.
before(async () => {
  const element = { addEventListener() {}, setAttribute() {}, append() {} };
  globalThis.document = { createElement: () => element };
  ({ entriesOf, fitting, routesOf } = await import("../../src/visualization/static/js/views/connections.js"));
});

const routes = () =>
  routesOf(
    [
      { key: "a", name: "seam_1", group: "weld", processor: "edges", path: "press:/out/a", state: "well" },
      { key: "b", name: "label", group: "pack", processor: "quality", path: "input/b", state: "failing" },
      { key: "c", name: "seam_2", group: "weld", processor: "quality", path: "input/c", state: "well" },
    ],
    {
      folders: [{ key: "a", client: "press", remote_path: "/out/a", path: "copies/a" }, { key: "b", client: null, path: "input/b" }, { key: "c", client: null, path: "input/c" }],
      clients: [{ name: "press", address: "192.0.2.7" }],
    },
    [{ processor_name: "edges", metric_name: "sharpness" }, { processor_name: "quality", metric_name: "sharpness" }, { processor_name: "quality", metric_name: "in_focus" }],
  );

const keys = (found) => found.map(({ key }) => key);

test("a route says where a folder is, and a line stays together", () => {
  const found = routes();
  assert.deepEqual(keys(found), ["a", "c", "b"]);
  assert.deepEqual([found[0].device, found[0].folder, found[0].metrics], ["192.0.2.7", "/out/a", ["sharpness"]]);
  assert.equal(found[1].device, "This machine");
});

test("everything that is chosen has to fit", () => {
  assert.deepEqual(keys(fitting(routes(), { metric: "sharpness" })), ["a", "c", "b"]);
  assert.deepEqual(keys(fitting(routes(), { metric: "sharpness", line: "weld" })), ["a", "c"]);
  assert.deepEqual(keys(fitting(routes(), { processor: "quality", line: "weld" })), ["c"]);
  assert.deepEqual(keys(fitting(routes(), { text: "SEAM quality" })), ["c"]);
  assert.deepEqual(keys(fitting(routes(), { text: "in_focus pack" })), ["b"]);
});

test("a list keeps its other entries when one of them is chosen", () => {
  const others = fitting(routes(), { processor: "edges" }, "processor");
  assert.deepEqual(entriesOf(others, ({ processor }) => [processor]), [{ name: "quality", folders: 2 }, { name: "edges", folders: 1 }]);
});
