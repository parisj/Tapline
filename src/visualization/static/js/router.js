/** Every page and its state has an address: #/files?processor=blob_detection. `file` opens a file beside any page. */

export const PAGES = ["control", "signals", "files", "processors", "pipeline", "log", "users", "security", "system", "account"];

/** Addresses of earlier versions. */
const MOVED = new Map([
  ["dashboard", "control"],
  ["overview", "control"],
  ["connections", "signals"],
  ["metrics", "signals"],
  ["algorithms", "processors"],
  ["pipelines", "processors"],
  ["artifacts-browser", "files"],
  ["tasks", "files"],
  ["health", "system"],
  ["storage", "system"],
  ["setup", "pipeline"],
]);

export function parse(hash) {
  const [path, query = ""] = hash.replace(/^#\/?/, "").split("?");
  const page = MOVED.get(path) ?? path;
  const { station, ...params } = current(Object.fromEntries(new URLSearchParams(query)));
  // A folder had its place below its processor, and was called a station.
  if (station) return { page: page === "files" ? page : "signals", params: { folder: station } };
  return { page: PAGES.includes(page) ? page : PAGES[0], params };
}

/** A task was named `task`, and the ranges of the metrics were minutes. */
const MINUTES = { 60: "1h", 1440: "24h" };

function current({ task, range, ...params }) {
  return { ...params, ...(task && { file: task }), ...(range && { range: MINUTES[range] ?? range }) };
}

export function address(page, params = {}) {
  const query = new URLSearchParams(Object.entries(params).filter(([, value]) => value)).toString();
  return `#/${page}${query ? `?${query}` : ""}`;
}
