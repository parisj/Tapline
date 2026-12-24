/** Every page and its state has an address: #/tasks?processor=blob_detection */

export const PAGES = ["overview", "tasks", "metrics", "processors", "pipeline", "log", "users", "security", "system", "account"];

/** Addresses of version 0.1.0. */
const MOVED = new Map([
  ["dashboard", "overview"],
  ["algorithms", "processors"],
  ["pipelines", "processors"],
  ["artifacts-browser", "tasks"],
  ["health", "system"],
  ["storage", "system"],
  ["setup", "pipeline"],
]);

export function parse(hash) {
  const [path, query = ""] = hash.replace(/^#\/?/, "").split("?");
  const page = MOVED.get(path) ?? path;
  return {
    page: PAGES.includes(page) ? page : PAGES[0],
    params: Object.fromEntries(new URLSearchParams(query)),
  };
}

export function address(page, params = {}) {
  const query = new URLSearchParams(Object.entries(params).filter(([, value]) => value)).toString();
  return `#/${page}${query ? `?${query}` : ""}`;
}
