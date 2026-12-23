/** Reads JSON from the server. A failure is a value too, so that every page can show it. */

const TIMEOUT_MS = 20_000;

export async function get(path, params = {}) {
  const query = new URLSearchParams(Object.entries(params).filter(([, value]) => value));
  try {
    const response = await fetch(`/api/${path}?${query}`, { signal: AbortSignal.timeout(TIMEOUT_MS) });
    if (!response.ok) return { ok: false, status: response.status, data: null };
    return { ok: true, status: response.status, data: await response.json() };
  } catch {
    return { ok: false, status: 0, data: null };
  }
}

/** Says why something is unknown: failure(result, "The tasks are") */
export function failure({ status }, subject) {
  const reason =
    status === 0
      ? "the dashboard server does not answer"
      : status === 503
        ? "the storage does not answer"
        : status === 400 || status === 404
          ? "this address is not valid"
          : "the server reported an error, see its log";
  return `${subject} unknown: ${reason}.`;
}

export const artifactPath = ({ bucket, key }) => `${bucket}/${key.split("/").map(encodeURIComponent).join("/")}`;
