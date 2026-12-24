/** Reads JSON from the server. A failure is a value too, so that every page can show it. */

const TIMEOUT_MS = 20_000;
const TRIAL_MS = 130_000; // runs a processor twice
const REASONS = {
  0: "the dashboard server does not answer",
  400: "this address is not valid",
  401: "you are not signed in any more",
  404: "this address is not valid",
  429: "too many requests, try again in a moment",
  503: "the storage does not answer",
  504: "the answer takes too long",
};

let refused = () => {};
/** Says what to do when the server wants a sign-in before it shows something. */
export const whenRefused = (act) => (refused = act);

export async function get(path, params = {}) {
  const query = new URLSearchParams(Object.entries(params).filter(([, value]) => value));
  try {
    const response = await fetch(`/api/${path}?${query}`, { signal: AbortSignal.timeout(TIMEOUT_MS) });
    if (response.status === 401) refused();
    if (!response.ok) return { ok: false, status: response.status, data: null };
    return { ok: true, status: response.status, data: await response.json() };
  } catch (error) {
    return { ok: false, status: error.name === "TimeoutError" ? 504 : 0, data: null };
  }
}

/** Asks the server to change something: { ok, status, data }. The header tells it that this page asks, and no other. */
export async function send(method, path, body = {}, timeout = path === "trial" ? TRIAL_MS : TIMEOUT_MS) {
  try {
    const response = await fetch(`/api/${path}`, {
      method,
      headers: { "Content-Type": "application/json", "X-Requested-By": "tapline" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(timeout),
    });
    return { ok: response.ok, status: response.status, data: await response.json().catch(() => null) };
  } catch (error) {
    return { ok: false, status: error.name === "TimeoutError" ? 504 : 0, data: null };
  }
}

/** Says why something was not done: the server's reason, or that there is none. */
export function refusal({ status, data }) {
  if (status === 0) return "The dashboard server does not answer, so nothing was done.";
  if (status === 504) return "The answer took too long, so it is not known whether this was done. Load the page again to see.";
  if (data?.wait_seconds) return `Too many attempts. Try again in ${Math.ceil(data.wait_seconds / 60)} min.`;
  return `${data?.error ?? "The server reported an error, see its log"}.`;
}

/** Says why something is unknown: failure(result, "The tasks are") */
export function failure({ status }, subject) {
  return `${subject} unknown: ${REASONS[status] ?? "the server reported an error, see its log"}.`;
}

export const artifactPath = ({ bucket, key }) => `${bucket}/${key.split("/").map(encodeURIComponent).join("/")}`;
