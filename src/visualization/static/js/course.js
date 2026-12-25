/** Draws the course of a value: the usual range, the other places, the value itself, and how far it is outside. */

import { svg } from "./dom.js";
import { count, plural } from "./format.js";
import { joined, path, plot, round, scaleOf, timeAxis } from "./plot.js";
import { bare, beyond, full, scaled, unitOf } from "./signals.js";

const known = (values) => values.filter((value) => value !== null && value !== undefined);
const SMALL = 220; // px; there is only room for the shape
let number = 0; // of clip paths and patterns: every drawing needs names of its own

/** The parts of a line between its gaps. */
const pieces = (points) => points.reduce((found, point) => (point ? [...found.slice(0, -1), [...found.at(-1), point]] : [...found, []]), [[]]).filter((piece) => piece.length);

/** The step next to a place in a chart. */
const nearestOf = (times, x) => (at) => times.reduce((best, time, i) => (Math.abs(x(time) - at) < Math.abs(x(times[best]) - at) ? i : best), 0);

/**
 * signal: { values, usual, kind, unit }. times: the ends of its steps.
 * isOne: the signal is that of one place, and not of all of them.
 * cause: drifting, silent or undefined. begin: since when. others: the places where all is well, see the server.
 * highlight: the values of one more place.
 */
export function drawCourse({ signal, times, cause, begin, others, isOne, isLarge, highlight, highlightName }) {
  return (width, height) => {
    const isSmall = width < SMALL;
    const { values, usual } = signal;
    const id = `course-${(number += 1)}`;
    const now = times.at(-1);
    const [left, right] = [0, width - (isSmall ? 8 : 44 + 76)];
    const [top, bottom] = [isSmall ? 3 : 24, height - (isSmall ? 3 : 28)];
    const isSilent = cause === "silent";
    const lines = !isSmall && !isSilent ? (others?.lines ?? []) : [];
    const band = !isSmall && !isSilent && others?.low.length ? others : null;
    const middle = !isSmall && isSilent && others?.count ? others.middle : [];
    const all = known([...values, ...(usual ?? []), ...lines.flat(), ...(band ? [...band.low, ...band.high] : []), ...middle, ...(highlight ?? [])]);
    if (!all.length) return { nodes: [svg("text", { x: left, y: 14 }, "Nothing was measured")], reading: null };
    let [low, high] = [Math.min(...all), Math.max(...all)];
    if (low === high) [low, high] = [low - 1, high + 1];
    const air = (high - low) * (isSmall ? 0.02 : 0.06);
    const [from, to] = [low - air, high + (isSmall ? air : 0)];
    const x = (time) => left + ((time - times[0]) / (now - times[0])) * (right - left);
    const y = (value) => bottom - ((value - from) / (to - from)) * (bottom - top);
    const line = (row) => path(joined(row.map((value, i) => (value === null ? null : [x(times[i]), y(value)]))));
    const nodes = [];

    if (usual) {
      nodes.push(svg("rect", { class: "usual", x: left, y: round(y(usual[1])), width: right - left, height: round(Math.max(1, y(usual[0]) - y(usual[1]))) }));
      if (!isSmall) nodes.push(svg("text", { x: left, y: round(Math.max(top - 8, y(usual[1]) - 8)) }, `Usually ${bare(usual[0], signal)} to ${full(usual[1], signal)}`));
    }
    if (!isSmall) {
      const share = (value) => scaled(value, signal);
      const { values: marks, digits } = scaleOf(share(from), share(to), Math.max(2, Math.min(4, Math.floor((bottom - top) / 52))));
      for (const mark of marks) {
        const at = Math.round(y(mark / share(1))) + 0.5;
        const isBelowUnit = at - top > 8 || !unitOf(signal); // Otherwise the number would lie on the unit.
        nodes.push(svg("line", { class: "grid", x1: left, x2: right, y1: at, y2: at }), isBelowUnit && svg("text", { x: width, y: at + 4.5, "text-anchor": "end" }, bare(mark / share(1), signal, digits)));
      }
      if (unitOf(signal)) nodes.push(svg("text", { x: width, y: top - 8, "text-anchor": "end" }, unitOf(signal)));
    }
    if (band) {
      const edge = (row) => row.map((value, i) => value !== null && `${round(x(times[i]))} ${round(y(value))}`).filter(Boolean);
      nodes.push(svg("path", { class: "others-band", d: `M${[...edge(band.high), ...edge(band.low).reverse()].join("L")}Z` }));
    }
    nodes.push(...lines.map((row) => svg("path", { class: "other", d: line(row) })));
    if (middle.length) nodes.push(svg("path", { class: "other-middle", d: line(middle) }));
    if (!isSmall && others?.count) {
      const at = isSilent ? known(others.middle).at(-1) : others.now ? (others.now[0] + others.now[1]) / 2 : null;
      const out = cause === "drifting" ? beyond(known(values).at(-1), usual) : 0;
      // The measure of the distance stands beside it and begins at the limit.
      const clear = (place) => (out < 0 ? Math.min(place, y(usual[0]) - 12) : out > 0 ? Math.max(place, y(usual[1]) + 12) : place);
      if (at !== null && at !== undefined) nodes.push(svg("text", { x: right + 12, y: round(clear(y(at)) + 4.5) }, cause || isOne ? plural(others.count, "other") : plural(others.count, "place")));
    }

    /* The value itself, cut where the trouble begins. */
    const stop = isSilent && begin ? begin : now;
    const step = times[1] - times[0];
    const points = values.map((value, i) => (value === null || times[i] - step >= stop ? null : [Math.min(times[i], stop), value]));
    const out = cause === "drifting" ? beyond(known(values).at(-1), usual) : 0;
    let [calm, wrong] = [points, []];
    if (cause === "drifting" && begin) {
      const first = points.findIndex((point) => point && point[0] >= begin);
      const [before, after] = [points.slice(0, Math.max(0, first)).findLast(Boolean), points[first]];
      const cut = before && after && after[0] > before[0] ? [Math.max(begin, times[0]), before[1] + ((after[1] - before[1]) * (Math.max(begin, times[0]) - before[0])) / (after[0] - before[0])] : after;
      if (first >= 0) [calm, wrong] = [[...points.slice(0, first), before ? cut : null], [cut, ...points.slice(first)]];
    }
    const drawn = (row) => path(joined(row.map((point) => point && [x(point[0]), y(point[1])])));
    const seen = wrong.filter(Boolean);
    if (seen.length && out) {
      const limit = y(out < 0 ? usual[0] : usual[1]);
      nodes.push(
        svg("clipPath", { id: `${id}-out` }, svg("rect", { x: left, y: out < 0 ? limit : 0, width, height: out < 0 ? height : limit })),
        svg("path", { class: "odd-area", "clip-path": `url(#${id}-out)`, d: `${drawn(seen)}L${round(x(seen.at(-1)[0]))} ${round(limit)}L${round(x(seen[0][0]))} ${round(limit)}Z` }),
      );
    }
    nodes.push(svg("path", { class: "course", d: drawn(calm), "stroke-width": isSmall ? 1.5 : isLarge ? 2 : 1.75 }));
    if (highlight) nodes.push(svg("path", { class: "highlight", d: line(highlight) }));
    if (seen.length) nodes.push(svg("path", { class: "odd-line", d: drawn(wrong), "stroke-width": isSmall ? 2 : isLarge ? 3 : 2.5 }));

    const end = points.findLast(Boolean);
    if (end) {
      const [ex, ey] = [x(end[0]), y(end[1])];
      if (isSilent) {
        const [above, below] = usual ? [y(usual[1]), y(usual[0])] : [top, bottom];
        nodes.push(
          svg("pattern", { id: `${id}-none`, width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, svg("line", { class: "odd-line", x1: 0, x2: 0, y1: 0, y2: 6, "stroke-width": 1.5 })),
          svg("rect", { x: round(ex), y: round(above), width: round(Math.max(0, right - ex)), height: round(below - above), fill: `url(#${id}-none)`, opacity: 0.55 }),
          !isSmall && svg("line", { class: "odd-line", x1: round(ex), x2: round(ex), y1: round(ey), y2: bottom }),
          svg("circle", { class: "hollow", cx: round(ex), cy: round(ey), r: isSmall ? 3.5 : 5 }),
        );
      } else {
        if (!isSmall && seen.length && begin > times[0]) nodes.push(svg("line", { class: "odd-line", x1: round(x(seen[0][0])), x2: round(x(seen[0][0])), y1: round(y(seen[0][1])), y2: bottom, opacity: 0.6 }));
        nodes.push(svg("circle", { class: cause === "drifting" ? "end is-odd" : "end", cx: round(ex), cy: round(ey), r: isSmall ? 3 : isLarge ? 5 : 4 }));
        if (!isSmall && out) {
          const limit = y(out < 0 ? usual[0] : usual[1]);
          const at = Math.round(right + 18) + 0.5;
          nodes.push(svg("path", { class: "odd-line", d: `M${at - 5} ${round(limit)}h10M${at} ${round(limit)}V${round(ey)}M${at - 5} ${round(ey)}h10`, "stroke-width": 1.5 }), svg("text", { class: "odd distance", x: at + 10, y: round((limit + ey) / 2 + 5) }, full(Math.abs(out), signal)));
        }
      }
    }
    if (highlight && highlightName) nodes.push(svg("text", { class: "bright", x: right + 12, y: round(y(known(highlight).at(-1)) + 4.5) }, highlightName));
    if (!isSmall) nodes.push(...timeAxis({ x, left, right, y: bottom, times, begin: cause ? begin : null }));
    const at = (i) => ({ x: x(Math.min(times[i], stop)), top, bottom, y: values[i] === null ? undefined : y(values[i]), time: times[i], value: values[i] });
    return { nodes: nodes.filter(Boolean), reading: { nearest: nearestOf(times, x), at, last: times.length - 1 } };
  };
}

/**
 * Failed files in steps of six minutes: nothing until it began, and then how many. A step nobody reported on stays open.
 * span: first and last moment of the axis, so that the chart below can have the same one.
 */
export function drawFailures({ failures, begin, span, title = "Failed files in 6 min" }) {
  return (width, height) => {
    const isSmall = width < SMALL;
    const every = failures.times[1] - failures.times[0];
    const [first, now] = span ?? [failures.times[0], failures.times.at(-1)];
    const shown = failures.times.map((time, i) => [Math.min(time, now), failures.counts[i]]).filter(([time]) => time > first);
    const [times, counts] = [shown.map(([time]) => time), shown.map(([, failed]) => failed)];
    const [left, right] = [0, width - (isSmall ? 8 : 44 + 76)];
    const [top, bottom] = [isSmall ? 4 : 26, height - (isSmall ? 3 : 28)];
    if (!known(counts).length) return { nodes: [svg("text", { x: left, y: 14 }, "The number of failed files is unknown")], reading: null };
    const most = Math.max(1, ...known(counts));
    const x = (time) => left + ((time - first) / (now - first)) * (right - left);
    const y = (value) => bottom - (value / most) * (bottom - top);
    const started = begin ?? first;
    const after = shown.filter(([time]) => time > started);
    const last = after.findLast(([, failed]) => failed !== null);
    const points = after.map(([time, failed]) => (failed === null ? null : [x(time), y(failed)]));
    // It rises from nothing where it began. What began before the axis is only known from there on.
    if (started > first && points[0]) points.unshift([x(started), y(0)]);
    const line = path(points);
    const nodes = [];
    if (!isSmall) {
      for (const mark of scaleOf(0, most, Math.max(2, Math.min(3, Math.floor((bottom - top) / 36)))).values.filter(Number.isInteger)) {
        const at = Math.round(y(mark)) + 0.5;
        nodes.push(svg("line", { class: "grid", x1: left, x2: right, y1: at, y2: at }), svg("text", { x: width, y: at + 4.5, "text-anchor": "end" }, count(mark)));
      }
      nodes.push(svg("text", { x: left, y: 12 }, title));
    }
    nodes.push(svg("path", { class: "course", d: path(times.map((time, i) => (time <= started && counts[i] !== null ? [x(time), y(counts[i])] : null))), "stroke-width": 1.75 }));
    if (last) {
      nodes.push(
        ...pieces(points).map((piece) => svg("path", { class: "odd-area", d: `${path(piece)}L${round(piece.at(-1)[0])} ${bottom}L${round(piece[0][0])} ${bottom}Z` })),
        svg("path", { class: "odd-line", d: line, "stroke-width": isSmall ? 2 : 2.5 }),
        svg("circle", { class: "end is-odd", cx: round(x(last[0])), cy: round(y(last[1])), r: isSmall ? 3 : 4 }),
        !isSmall && svg("text", { class: "odd", x: right + 12, y: round(y(last[1]) + 4.5) }, plural(last[1], "file")),
      );
    }
    if (!isSmall) nodes.push(...timeAxis({ x, left, right, y: bottom, times: [first, now], begin }));
    const at = (i) => ({ x: x(times[i]), top, bottom, y: counts[i] === null ? undefined : y(counts[i]), time: times[i], from: times[i] - every, failed: counts[i] });
    return { nodes: nodes.filter(Boolean), reading: { nearest: nearestOf(times, x), at, last: times.length - 1 } };
  };
}

/** The small course in a list. The numbers beside it are the ends of the usual range, at their height. */
export function drawSpark(signal, times, hasLimits) {
  return (width, height) => {
    const { values, usual, since } = signal;
    const right = width - (hasLimits ? 54 : 6);
    const all = known([...values, ...(usual ?? [])]);
    if (!all.length) return { nodes: [], reading: null };
    let [low, high] = [Math.min(...all), Math.max(...all)];
    if (low === high) [low, high] = [low - 1, high + 1];
    const x = (time) => ((time - times[0]) / (times.at(-1) - times[0])) * (right - 4);
    const y = (value) => height - 3 - ((value - low) / (high - low)) * (height - 6);
    const nodes = [];
    if (usual) {
      const [above, below] = [y(usual[1]), y(usual[0])];
      nodes.push(svg("rect", { class: "usual", x: 0, y: round(above), width: right, height: round(Math.max(1, below - above)) }));
      if (hasLimits) {
        let [first, second] = [above + 9, below];
        if (second - first < 13) [first, second] = [(first + second) / 2 - 6.5, (first + second) / 2 + 6.5];
        nodes.push(svg("text", { x: right + 6, y: round(first) }, bare(usual[1], signal)), svg("text", { x: right + 6, y: round(second) }, bare(usual[0], signal)));
      }
    }
    const points = values.map((value, i) => (value === null ? null : [x(times[i]), y(value)]));
    const cut = since ? times.findIndex((time) => time >= since) : -1;
    nodes.push(svg("path", { class: "course", d: path(joined(cut >= 0 ? points.slice(0, cut + 1) : points)), "stroke-width": 1.5 }));
    if (cut >= 0) nodes.push(svg("path", { class: "odd-line", d: path(joined(points.slice(cut))), "stroke-width": 2 }));
    const end = points.findLast(Boolean);
    if (end) nodes.push(svg("circle", { class: cut >= 0 ? "end is-odd" : "end", cx: round(end[0]), cy: round(end[1]), r: 2.5 }));
    const at = (i) => ({ x: x(times[i]), top: 0, bottom: height, y: values[i] === null ? undefined : y(values[i]), radius: 3, time: times[i], value: values[i] });
    return { nodes, reading: { nearest: nearestOf(times, x), at, last: times.length - 1 } };
  };
}

export const spark = (signal, times, { hasLimits, onread } = {}) => plot(drawSpark(signal, times, hasLimits), { look: "spark", onread });
