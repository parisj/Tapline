/** Draws what a file looks like that is no picture: a table, a text, or the course of a sound or a signal. */

import { get } from "./api.js";
import { svg } from "./dom.js";
import { linear } from "./scale.js";

const SMALL = [240, 160];
const LARGE = [520, 346];
const ROW = 17;
const LEFT = 14;
const SIGN = 5.8; // width of a letter of the fixed font at its size
const AIR = 18;

const PICTURES = ["jpg", "jpeg", "png", "bmp", "tif", "tiff", "webp", "gif"];

/** What has no ending may be a picture: that is what the pipeline took before it took anything else. */
export const isPicture = (name) => !name?.includes(".") || PICTURES.includes(name.split(".").at(-1).toLowerCase());

const cut = (text, most) => (text.length > most ? `${text.slice(0, Math.max(1, most - 1))}…` : text);

const text = (x, y, content, look) => svg("text", { x, y, class: look }, content);

/** The outline of a curve given as lowest and highest value of every piece. */
export function outline(curve, [width, height]) {
  const x = linear([0, curve.length - 1], [0, width]);
  const all = curve.flat();
  const y = linear([Math.min(...all), Math.max(...all)], [height - AIR, AIR]);
  const at = (value, i) => `${x(i).toFixed(1)} ${y(value).toFixed(1)}`;
  const isLine = curve.every(([low, high]) => low === high);
  const top = curve.map(([, high], i) => at(high, i));
  if (isLine) return { d: `M${top.join("L")}`, isLine };
  return { d: `M${top.join("L")}L${curve.map(([low], i) => at(low, i)).reverse().join("L")}Z`, isLine };
}

function table({ columns, rows, first, mark }, [width, height]) {
  const shown = columns.slice(0, Math.max(1, Math.floor(width / 58)));
  const room = (width - 2 * LEFT) / shown.length;
  const letters = Math.floor(room / SIGN) - 1;
  const cells = (row, y, look) => shown.map((_, i) => text(LEFT + i * room, y, cut(row[i] ?? "", letters), look));
  return [
    cells(columns, 20, "quiet"),
    rows.slice(0, Math.floor((height - 28) / ROW)).map((row, i) => cells(row, 40 + i * ROW, first + i === mark ? "wrong" : null)),
  ];
}

const lines = ({ lines: all, first, mark }, [width, height]) =>
  all.slice(0, Math.floor((height - 8) / ROW)).map((line, i) => text(LEFT, 20 + i * ROW, cut(line, Math.floor((width - 2 * LEFT) / SIGN)), first + i === mark ? "wrong" : "quiet"));

/** found: the answer of the server. Tables with a signal in them are shown as its course, unless a row is marked. */
export function drawing(found, isLarge = false) {
  const size = isLarge ? LARGE : SMALL;
  const isCurve = Boolean(found.curve);
  const { d, isLine } = isCurve ? outline(found.curve, size) : {};
  return svg(
    "svg",
    { class: `drawing ${found.kind}`, viewBox: `0 0 ${size.join(" ")}`, preserveAspectRatio: isCurve ? "none" : "xMinYMin slice", "aria-hidden": "true" },
    isCurve ? svg("path", { class: isLine ? "course-of-file" : "body-of-file", d }) : found.kind === "table" ? table(found, size) : lines(found, size),
  );
}

const MOST_KEPT = 400;
const answers = new Map();

/**
 * Asks once for each file: { ok, status, data }. A failure is not remembered, it may only have been the connection.
 * A file that fails later gets a mark, so the state is part of the question.
 */
export async function previewOf({ task_id: id, state }) {
  const key = `${id} ${state}`;
  if (answers.size >= MOST_KEPT) answers.clear();
  if (!answers.has(key)) answers.set(key, get(`files/${encodeURIComponent(id)}/preview`, { state }));
  const answer = await answers.get(key);
  if (!answer.ok && answer.status !== 404) answers.delete(key);
  return answer;
}
