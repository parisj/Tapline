/** How the setup is shown: values with their defaults, and whether the running pipeline uses them. */

import { h } from "./dom.js";
import { breakable, processorLink, table } from "./parts.js";

export const STATES = {
  applied: ["up", "The pipeline runs with these settings."],
  changed: ["unknown", "The files were changed after the pipeline started. Restart the pipeline to use what is shown here."],
  invalid: ["down", "The pipeline does not start with these files."],
  unknown: ["unknown", "The pipeline does not say which settings it uses. It reads these files when it starts."],
};

/** A value as it is written in the file. */
export function written(value) {
  if (value === null || value === undefined) return "–";
  if (Array.isArray(value)) return value.map(written).join(", ");
  return typeof value === "string" && value === "" ? '""' : String(value);
}

/** Settings that differ from the default of their processor. Without a declaration there is no default to differ from. */
export const changed = (settings) => settings.filter(({ value, default: standard }) => standard !== null && value !== standard);

export const state = ({ state: name }) => h("span", { class: `state ${STATES[name][0]}` }, h("i"), h("span", null, STATES[name][1]));

/** Everything that is wrong, with the file to fix it in. */
export const problems = ({ problems: found, root }) =>
  found.length > 0 &&
  h(
    "ul",
    { class: "problems" },
    found.map(({ file, message }) => h("li", null, h("div", { class: "danger" }, message), h("code", { class: "muted" }, `${root}/${file}`))),
  );

export const settingsTable = (label, settings) =>
  table(
    label,
    [
      { name: "Setting", cell: ({ name, meaning }) => [h("div", { class: "setting" }, breakable(name)), meaning && h("div", { class: "muted" }, meaning)] },
      { name: "Value", num: true, cell: ({ value, default: standard }) => h("span", { class: `value ${changed([{ value, default: standard }]).length ? "is-changed" : ""}` }, written(value)) },
      { name: "Default", num: true, cell: ({ default: standard }) => h("span", { class: "value muted" }, written(standard)) },
    ],
    settings,
    "settings",
  );

export const folderTable = (folders, root) =>
  table(
    "Folders",
    [
      { name: "Folder", cell: ({ path }) => h("span", { class: "mono" }, breakable(path)) },
      { name: "Processor", cell: ({ processor, version }) => (processor ? [processorLink(processor), " ", h("span", { class: "muted" }, version)] : h("span", { class: "danger" }, "None")) },
      { name: "Settings file", wide: true, cell: ({ file }) => file && h("code", null, `${root}/${file}`) },
      { name: "Changed from default", num: true, wide: true, cell: ({ settings }) => (settings.length ? `${changed(settings).length} of ${settings.length}` : "–") },
    ],
    folders,
  );
