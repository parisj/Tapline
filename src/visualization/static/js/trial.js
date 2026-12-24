/** What other settings would measure, next to what the ones in the file measure. */

import { h } from "./dom.js";
import { UNKNOWN, duration, number, percent, plural } from "./format.js";
import { table } from "./parts.js";

/** One metric over the tried files as a short text. */
export function summary(found) {
  if (!found) return UNKNOWN;
  if ("share" in found) return percent(found.share);
  if ("mean" in found) return number(found.mean);
  if ("values" in found) return Object.entries(found.values).map(([name, count]) => `${name} ${count}`).join(", ");
  return plural(found.count, "value");
}

const range = (found) => (found && "min" in found && found.min !== found.max ? `${number(found.min)} to ${number(found.max)}` : null);

export function comparison({ files, now, changed }) {
  const names = [...new Set([...Object.keys(now.metrics), ...Object.keys(changed.metrics)])];
  const rows = [
    ...names.map((name) => ({ name, one: now.metrics[name], other: changed.metrics[name] })),
    { name: "Failed files", isCount: true, text: [String(now.failed.length), String(changed.failed.length)] },
    { name: "Time per file", text: [duration(now.ms_per_file), duration(changed.ms_per_file)] },
  ];
  const cell = (found, text, isOther) => [h("div", { class: isOther ? "value is-changed" : "value" }, text ?? summary(found)), range(found) && h("div", { class: "muted aside" }, range(found))];
  const isDifferent = ({ one, other, text, isCount }) => (text ? isCount && text[0] !== text[1] : JSON.stringify(one) !== JSON.stringify(other));
  const [image] = changed.images;
  return h(
    "section",
    { class: "trial", role: "status", "aria-label": "Result of the trial" },
    h("h3", null, `Tried on ${plural(files.length, "file")}`),
    h("p", { class: "muted aside" }, `The newest in the folder: ${files.join(", ")}. Nothing was saved.`),
    table(
      "Comparison",
      [
        { name: "Mean per file", cell: ({ name, text }) => (text ? name : h("span", { class: "setting" }, name)) },
        { name: "Now", num: true, cell: ({ one, text }) => cell(one, text?.[0]) },
        { name: "With your changes", num: true, cell: (row) => cell(row.other, row.text?.[1], isDifferent(row)) },
      ],
      rows,
      "settings",
    ),
    changed.failed.length > 0 && h("pre", { class: "difference", tabindex: "0", "aria-label": "Errors" }, changed.failed.map(({ file, error }) => `${file}: ${error}\n`)),
    image && h("figure", { class: "tried" }, h("img", { src: `data:image/png;base64,${image.png}`, alt: `${image.name} of ${image.file}, with your changes` }), h("p", { class: "muted aside" }, `${image.name} of ${image.file}, with your changes`)),
  );
}
