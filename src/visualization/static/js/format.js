/** Turns values into text. A value nobody could read becomes a dash, never a zero. */

export const UNKNOWN = "–";

const known = (value) => value !== null && value !== undefined && !Number.isNaN(value);
const orUnknown = (format) => (value, ...rest) => (known(value) ? format(value, ...rest) : UNKNOWN);

export const count = orUnknown((value) => value.toLocaleString("en-US"));

export const percent = orUnknown((share) => {
  if (share === 0 || share === 1) return `${share * 100} %`;
  const rounded = Math.min(99.9, Math.max(0.1, Math.round(share * 1000) / 10));
  return `${rounded} %`;
});

export const duration = orUnknown((ms) => {
  if (ms < 10) return `${ms.toFixed(1)} ms`;
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
});

export const number = orUnknown((value) => {
  if (typeof value !== "number") return String(value);
  const size = Math.abs(value);
  if (size !== 0 && (size < 0.001 || size >= 1e9)) return value.toExponential(2);
  if (size >= 1000) return Math.round(value).toLocaleString("en-US");
  return String(Number(value.toPrecision(3))).replace("-", "\u2212");
});

/** Labels for an axis: as many digits as it takes to tell the ticks apart. */
export function axis(ticks) {
  const digits = Math.min(10, Math.max(0, -Math.floor(Math.log10(Math.abs(ticks[1] - ticks[0]) || 1) + 1e-9)));
  const size = Math.max(...ticks.map(Math.abs));
  if (size >= 1e9 || digits > 6) return (value) => value.toExponential(2);
  return (value) => value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits }).replace("-", "\u2212");
}

export const bytes = orUnknown((size) => {
  if (size < 1024) return `${size} B`;
  const units = ["KB", "MB", "GB", "TB"];
  const step = Math.min(units.length, Math.floor(Math.log2(size) / 10));
  return `${(size / 1024 ** step).toFixed(1)} ${units[step - 1]}`;
});

export const ago = orUnknown((time, now = Date.now()) => {
  const minutes = Math.floor((now - Date.parse(time)) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 1440) return `${Math.floor(minutes / 60)} h ago`;
  return time.slice(0, 10);
});

/** How long something has lasted, from a time in seconds. */
export const since = orUnknown((from, now = Date.now() / 1000) => {
  const minutes = Math.max(1, Math.round((now - from) / 60));
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ""}`;
});

export const clock = (seconds) =>
  new Date(seconds * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

/** Names the times of an axis: the hour within a day, and the day beyond. */
export const timeAxis = (times) => (times.at(-1) - times[0] > 86_400 ? (seconds) => new Date(seconds * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : clock);

/** Date and time, for a log that is read later. */
export const moment = (seconds) =>
  new Date(seconds * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });

export const date = (seconds) => new Date(seconds * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });

/** All files that were worked on, or null when one part is unknown. */
export const worked = ({ completed, failed }) => (typeof completed === "number" && typeof failed === "number" ? completed + failed : null);

/** A name from the code as it is read: blob_count becomes "Blob count". */
export const words = (name) => {
  const text = name.replaceAll("_", " ").trim();
  return text ? text[0].toUpperCase() + text.slice(1) : name;
};

export const plural = (value, noun) => `${count(value)} ${noun}${value === 1 ? "" : "s"}`;
