/** The arithmetic behind the charts. No drawing here. */

export function linear([from, to], [start, end]) {
  const span = to - from || 1;
  return (value) => start + ((value - from) / span) * (end - start);
}

/** Round numbers that enclose the data, about `wanted` steps apart. */
export function ticks(min, max, wanted) {
  if (min === max) {
    if (min === 0) return [0, 1];
    const margin = Math.abs(min) * 0.1;
    return ticks(min - margin, max + margin, wanted);
  }
  const rough = (max - min) / wanted;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((factor) => factor * power).find((candidate) => candidate >= rough);
  const first = Math.floor(min / step + 1e-9);
  const last = Math.ceil(max / step - 1e-9);
  return Array.from({ length: last - first + 1 }, (_, i) => Number(((first + i) * step).toPrecision(12)));
}

/** Opacity of a heat map cell. The lowest count stays visible next to an empty cell. */
export const density = (value, max) => (value <= 0 || max <= 0 ? 0 : 0.15 + 0.85 * (value / max));

const pairs = (trace) => trace.x.map((x, i) => [x, trace.y[i]]);

/** The server describes stored charts in Plotly's format. Returns null for a type we do not draw. */
export function fromPlotly({ data = [] }) {
  const [first] = data;
  if (first?.type === "bar") return { kind: "bars", labels: first.x, values: first.y };
  if (first?.type === "heatmap") return { kind: "heatmap", rows: first.z, x: first.x, y: first.y };
  if (first?.type === "scatter") {
    const points = data.find((trace) => trace.mode === "markers");
    const outline = data.find((trace) => trace.mode === "lines");
    return { kind: "scatter", points: points ? pairs(points) : [], outline: outline ? pairs(outline) : null };
  }
  return null;
}
