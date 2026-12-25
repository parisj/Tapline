/** What a processor did over time, as files per step. */

/** Files per step from rates per minute. A rate is null where nothing was recorded, and stays null in the result. */
export function filesPerStep(completed, failed, seconds) {
  const files = (rate) => (rate === null ? null : Math.round((rate * seconds) / 60));
  return completed.map((rate, i) => (rate === null ? null : { completed: files(rate), failed: files(failed ? failed[i] : 0) }));
}
