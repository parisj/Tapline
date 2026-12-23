/** Reads JSON from the server. A failure is a value too, so that every page can show it. */

export async function get(path, params = {}) {
  const query = new URLSearchParams(Object.entries(params).filter(([, value]) => value));
  try {
    const response = await fetch(`/api/${path}?${query}`);
    return response.ok ? { ok: true, data: await response.json() } : { ok: false, data: null };
  } catch {
    return { ok: false, data: null };
  }
}

export const artifactPath = ({ bucket, key }) => `${bucket}/${key.split("/").map(encodeURIComponent).join("/")}`;
