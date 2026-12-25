/** The file itself: the lines of a log or a table with the broken one marked, or the course of a sound with its scale. */

import { isPicture } from "./drawing.js";
import { h, svg } from "./dom.js";
import { nameOf, preview as picture } from "./file.js";
import { words } from "./format.js";
import { path, plot, round, scaleOf } from "./plot.js";
import { minus } from "./signals.js";

const MOST = 12;

const cells = (row) => row.map((cell) => cell || "\u2013").join("   ");

/** The beginning of a text or a table: [{ number, text, isWrong }]. The names of the columns have no number. */
export function rowsOf({ kind, lines, columns, rows, first, mark }) {
  if (kind === "text") return lines.map((text, i) => ({ number: first + i, text, isWrong: first + i === mark }));
  const wide = columns.map((name, i) => Math.max(name.length, ...rows.map((row) => (row[i] ?? "").length)));
  const pad = (row) => cells(wide.map((width, i) => (row[i] || "\u2013").padEnd(width)));
  return [{ number: "", text: pad(columns) }, ...rows.map((row, i) => ({ number: first + i, text: pad(row), isWrong: first + i === mark }))];
}

/** The file that failed and why, for the control center. */
export function linesOf({ file, reason }, found) {
  if (!file) return reason && h("p", { class: "evidence-head" }, h("span", { class: "quiet" }, reason));
  return h("div", { class: "evidence" }, h("p", { class: "evidence-head" }, h("b", null, nameOf(file)), reason && h("span", { class: "quiet" }, reason)), listOf(file, found));
}

function listOf(file, found) {
  if (found?.kind === "text" || (found?.kind === "table" && !found.curve)) {
    return h("ol", null, rowsOf(found).slice(0, MOST).map(({ number, text, isWrong }) => h("li", { class: isWrong && "is-wrong" }, h("i", null, number), h("span", null, text))));
  }
  return found?.curve ? plot(drawWave(found), { look: "wave" }) : isPicture(file.name) || found === null ? picture(file, "sight", "(max-width: 48rem) 100vw, 34rem") : null;
}

/** All there is to see of a file, for the page of a signal. */
export const fileOf = (file, found) => listOf(file, found);

/** A sound or a signal of a sensor as a body between its lowest and highest values, with a scale. */
function drawWave({ curve, seconds, columns, kind }) {
  return (width, height) => {
    const [left, top, bottom] = [48, 20, height - (seconds ? 22 : 6)];
    const most = Math.max(...curve.flat().map(Math.abs)) || 1;
    const x = (i) => left + (i / (curve.length - 1)) * (width - left - 2);
    const y = (value) => (top + bottom) / 2 - (value / most) * ((bottom - top) / 2);
    const { values, digits } = scaleOf(-most, most, Math.max(2, Math.min(5, Math.floor((bottom - top) / 34))));
    const body = `${path(curve.map(([, high], i) => [x(i), y(high) - 0.5]))}L${curve.map(([low], i) => `${round(x(i))} ${round(y(low) + 0.5)}`).reverse().join("L")}Z`;
    return {
      nodes: [
        svg("text", { x: left, y: 11 }, kind === "sound" ? "Amplitude" : words(columns?.at(-1) ?? "")),
        ...values.flatMap((value) => [svg("line", { class: "grid", x1: left, x2: width, y1: round(y(value)), y2: round(y(value)) }), svg("text", { x: 0, y: round(y(value)) + 4.5 }, minus(value.toFixed(digits)))]),
        svg("path", { class: "wave-body", d: body }),
        ...(seconds ? [svg("text", { x: left, y: height - 4 }, "0 s"), svg("text", { x: width, y: height - 4, "text-anchor": "end" }, `${Number(seconds.toFixed(1))} s`)] : []),
      ],
      reading: null,
    };
  };
}
