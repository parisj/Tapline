import assert from "node:assert/strict";
import { test } from "node:test";

import { artifactPath, failure, get } from "../../src/visualization/static/js/api.js";

const answer = (status, body) => async () => new Response(JSON.stringify(body), { status });

test("a failure keeps its status, and the reason follows from it [AC-UI-1.1]", async () => {
  const reasons = [];
  for (const fetcher of [answer(503, {}), answer(500, {}), answer(400, {}), async () => Promise.reject(new TypeError()), async () => Promise.reject(new DOMException("", "TimeoutError")), answer(429, {})]) {
    globalThis.fetch = fetcher;
    const result = await get("tasks");
    assert.equal(result.ok, false);
    assert.equal(result.data, null);
    reasons.push(failure(result, "The tasks are"));
  }
  assert.deepEqual(reasons, [
    "The tasks are unknown: the storage does not answer.",
    "The tasks are unknown: the server reported an error, see its log.",
    "The tasks are unknown: this address is not valid.",
    "The tasks are unknown: the dashboard server does not answer.",
    "The tasks are unknown: the answer takes too long.",
    "The tasks are unknown: too many requests, try again in a moment.",
  ]);
});

test("an answer is parsed, and empty parameters are left out", async () => {
  let asked;
  globalThis.fetch = async (url) => ((asked = url), new Response('{"a": 1}'));
  assert.deepEqual((await get("tasks", { limit: 5, processor: "" })).data, { a: 1 });
  assert.equal(asked, "/api/tasks?limit=5");
});

test("artifact names cannot leave their path", () => {
  assert.equal(artifactPath({ bucket: "artifacts", key: "ab/c d?#" }), "artifacts/ab/c%20d%3F%23");
});
