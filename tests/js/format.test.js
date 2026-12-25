import assert from "node:assert/strict";
import { test } from "node:test";

import { UNKNOWN, ago, axis, bytes, count, duration, number, percent, worked, since, words } from "../../src/visualization/static/js/format.js";

test("a missing value is a dash and never zero", () => {
  for (const format of [ago, bytes, count, duration, number, percent]) {
    assert.equal(format(null), UNKNOWN);
    assert.equal(format(undefined), UNKNOWN);
    assert.equal(format(Number.NaN), UNKNOWN);
  }
});

test("zero is a value", () => {
  assert.equal(count(0), "0");
  assert.equal(percent(0), "0 %");
  assert.equal(number(0), "0");
});

test("counts are grouped", () => assert.equal(count(1234567), "1,234,567"));

test("percent never rounds a failure away", () => {
  assert.equal(percent(1), "100 %");
  assert.equal(percent(0.9999), "99.9 %");
  assert.equal(percent(0.0001), "0.1 %");
  assert.equal(percent(0.975), "97.5 %");
});

test("durations use the unit that fits", () => {
  assert.equal(duration(4.26), "4.3 ms");
  assert.equal(duration(184), "184 ms");
  assert.equal(duration(2450), "2.5 s");
  assert.equal(duration(192000), "3 min 12 s");
  assert.equal(duration(119_999), "2 min 0 s");
});

test("numbers keep three significant digits and no noise", () => {
  assert.equal(number(0.123456), "0.123");
  assert.equal(number(1234.5), "1,235");
  assert.equal(number(12.5), "12.5");
  assert.equal(number(0.0000123), "1.23e-5");
});

test("sizes", () => {
  assert.equal(bytes(512), "512 B");
  assert.equal(bytes(1536), "1.5 KB");
  assert.equal(bytes(5 * 1024 ** 3), "5.0 GB");
});

test("times are relative until a day has passed", () => {
  const now = Date.parse("2026-12-23T12:00:00Z");
  assert.equal(ago("2026-12-23T11:59:40Z", now), "just now");
  assert.equal(ago("2026-12-23T11:20:00Z", now), "40 min ago");
  assert.equal(ago("2026-12-23T03:00:00Z", now), "9 h ago");
  assert.equal(ago("2026-12-20T12:00:00Z", now), "2026-12-20");
});

test("a value that is not a number is shown as it is", () => {
  assert.equal(number(true), "true");
  assert.equal(number("round"), "round");
});

test("axis labels tell neighbouring ticks apart", () => {
  assert.deepEqual([1000.1, 1000.2].map(axis([1000.1, 1000.2])), ["1,000.1", "1,000.2"]);
  assert.deepEqual([0, 50].map(axis([0, 50])), ["0", "50"]);
  assert.deepEqual([0, 0.02].map(axis([0, 0.02])), ["0.00", "0.02"]);
});

test("files include the failed ones, and are unknown when a part is", () => {
  assert.equal(worked({ completed: 41, failed: 4 }), 45);
  assert.equal(worked({ completed: 41, failed: null }), null);
  assert.equal(worked({}), null);
});

test("names from the code are written as they are read", () => {
  assert.equal(words("blob_count"), "Blob count");
  assert.equal(words("ok"), "Ok");
  assert.equal(words("_"), "_");
});

test("how long something lasts is said in minutes and hours", () => {
  assert.equal(since(1000, 1010), "1 min");
  assert.equal(since(1000, 1000 + 52 * 60), "52 min");
  assert.equal(since(1000, 1000 + 125 * 60), "2 h 5 min");
  assert.equal(since(1000, 1000 + 60 * 60), "1 h");
});
