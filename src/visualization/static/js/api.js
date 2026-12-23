/** Reads JSON from the server. A failure is a value too, so that every page can show it. */

const TIMEOUT_MS = 20_000;
const REASONS = {
  0: "the dashboard server does not answer",
  400: "this address is not valid",
  404: "this address is not valid",
  429: "too many requests, try again in a moment",
  503: "the storage does not answer",
  504: "the answer takes too long",
};

export async function get(path, params = {}) {
  const query = new URLSearchParams(Object.entries(params).filter(([, value]) => value));
  try {
    const response = await fetch(`/api/${path}?${query}`, { signal: AbortSignal.timeout(TIMEOUT_MS) });
    if (!response.ok) return { ok: false, status: response.status, data: null };
    return { ok: true, status: response.status, data: await response.json() };
  } catch (error) {
    return { ok: false, status: error.name === "TimeoutError" ? 504 : 0, data: null };
  }
}

/** Says why something is unknown: failure(result, "The tasks are") */
export function failure({ status }, subject) {
  return `${subject} unknown: ${REASONS[status] ?? "the server reported an error, see its log"}.`;
}

export const artifactPath = ({ bucket, key }) => `${bucket}/${key.split("/").map(encodeURIComponent).join("/")}`;
