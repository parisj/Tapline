import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { test } from "node:test";

/** The few parts of the DOM that h() uses. */
class FakeNode {
  constructor(tag) {
    this.tag = tag;
    this.attributes = {};
    this.children = [];
    this.listeners = {};
  }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, listener) { this.listeners[name] = listener; }
  append(...children) { this.children.push(...children); }
}
globalThis.Node = FakeNode;
globalThis.document = {
  createElement: (tag) => new FakeNode(tag),
  createElementNS: (_, tag) => new FakeNode(tag),
};
const { h } = await import("../../src/visualization/static/js/dom.js");

test("content is added as text and never parsed [AC-UI-3.1]", () => {
  const cell = h("td", { title: '"><script>' }, "<img src=x onerror=alert(1)>");
  assert.deepEqual(cell.children, ["<img src=x onerror=alert(1)>"]);
  assert.equal(cell.attributes.title, '"><script>');
});

test("no module parses HTML or evaluates strings [AC-UI-3.1]", () => {
  const root = new URL("../../src/visualization/static/js/", import.meta.url);
  for (const file of readdirSync(root, { recursive: true }).filter((name) => name.endsWith(".js"))) {
    const code = readFileSync(new URL(file, root), "utf8");
    assert.doesNotMatch(code, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|DOMParser|\beval\(|new Function/, file);
  }
});

test("listeners, flags and empty children", () => {
  const press = () => {};
  const button = h("button", { onclick: press, disabled: true, hidden: false }, null, [1, false, "x"]);
  assert.equal(button.listeners.click, press);
  assert.deepEqual(button.attributes, { disabled: "" });
  assert.deepEqual(button.children, ["1", "x"]);
});
