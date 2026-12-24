import assert from "node:assert/strict";
import { test } from "node:test";

import { urgent } from "../../src/visualization/static/js/lanes.js";

const one = (name, failed) => ({ name, failed });

test("the processor with the most failures comes first", () => assert.equal(urgent([one("a", 0), one("b", 2), one("c", 5)]).name, "c"));
test("without failures the order of the folders holds", () => assert.equal(urgent([one("a", 0), one("b", 0)]).name, "a"));
test("unknown failures are none that could be counted", () => assert.equal(urgent([one("a", null), one("b", 1)]).name, "b"));
test("without processors there is none", () => assert.equal(urgent([]), undefined));
