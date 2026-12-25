/** The arithmetic behind the charts. No drawing here. */

export function linear([from, to], [start, end]) {
  const span = to - from || 1;
  return (value) => start + ((value - from) / span) * (end - start);
}

/** Round numbers that enclose the data, about `wanted` steps apart, and at least `least` from each other. */
export function ticks(min, max, wanted, least = 0) {
  if (min === max) {
    if (min === 0) return [0, 1];
    const margin = Math.abs(min) * 0.1;
    return ticks(min - margin, max + margin, wanted, least);
  }
  const rough = (max - min) / wanted;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((factor) => factor * power).find((candidate) => candidate >= rough);
  if (step < least) return ticks(min, Math.max(max, min + least * wanted), wanted);
  const first = Math.floor(min / step + 1e-9);
  const last = Math.ceil(max / step - 1e-9);
  return Array.from({ length: last - first + 1 }, (_, i) => Number(((first + i) * step).toPrecision(12)));
}

/** Opacity of a heat map cell. The lowest count stays visible next to an empty cell. */
export const density = (value, max) => (value <= 0 || max <= 0 ? 0 : 0.15 + 0.85 * (value / max));

/** Smallest and largest value. Math.min(...values) fails beyond about 100,000 values. */
export function extent(values) {
  let [min, max] = [Infinity, -Infinity];
  for (const value of values) {
    if (value === null) continue;
    if (value < min) min = value;
    if (value > max) max = value;
  }
  return min > max ? [0, 0] : [min, max];
}
