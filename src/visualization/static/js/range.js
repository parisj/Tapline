/** The time range. It is chosen once and holds on every page, for as long as the window is open. */

import { choice } from "./parts.js";

export const RANGES = [["1h", "1 hour"], ["6h", "6 hours"], ["24h", "24 hours"]];
export const ALL = "all"; // only for metrics: figures about files end with what Prometheus keeps
export const MINUTES = { "1h": 60, "6h": 360, "24h": 1440 };

const KEY = "tapline.range";

/** Returns the params with the range that applies, and remembers one that was chosen. */
export function withRange(params, page, storage = sessionStorage) {
  const { range } = params;
  if (Object.hasOwn(MINUTES, range ?? "")) storage.setItem(KEY, range);
  if (range === ALL && page === "signals" && params.tab === "values") return params;
  // An hour is too short to see that something changed.
  const usual = ["control", "signals"].includes(page) ? "6h" : RANGES[0][0];
  return { ...params, range: Object.hasOwn(MINUTES, range ?? "") ? range : (storage.getItem(KEY) ?? usual) };
}

export const rangeChoice = (range, hrefOf, options = RANGES) => choice("Time range", options, range, hrefOf);
