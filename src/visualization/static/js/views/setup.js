/** What is configured, does the pipeline use it, and how do I change it? */

import { failure, get } from "../api.js";
import { h } from "../dom.js";
import { block, breakable, heading, loading, notice, processorLink, table } from "../parts.js";
import { folderTable, problems, state, written } from "../setup.js";

export const title = () => "Setup";

export const load = () => ({ setup: get("setup") });

export function render({ setup: result }) {
  const head = heading("Setup");
  if (!result) return [head, loading()];
  if (!result.ok) return [head, notice(failure(result, "The settings are"))];
  const { data } = result;
  const unused = data.processors.filter(({ folders }) => !folders.length);
  return [
    head,
    h("section", { class: "block intro", "aria-label": "State" }, state(data), problems(data)),
    data.folders.length > 0 && block("Folders and their processors", folderTable(data.folders, data.root), data.notes.map(({ message }) => h("p", { class: "muted aside" }, message))),
    block("Change it", guides(data.root)),
    unused.length > 0 && block("Processors without a folder", unusedTable(unused)),
    block("Pipeline and connections", generalTable(data.general, data.root)),
  ];
}

const command = (text) => h("code", { class: "command" }, text);
const guide = (name, ...steps) => h("section", null, h("h3", null, name), h("ol", null, steps.map((step) => h("li", null, step))));

const guides = (root) =>
  h(
    "div",
    { class: "guides" },
    guide(
      "Change a setting",
      ["Open the processor to see its settings, and edit the file named there."],
      ["Check the files.", command("pixi run check-setup")],
      ["Restart the pipeline. It reads the files when it starts."],
    ),
    guide(
      "Watch another folder",
      ["Name the folder and a processor. The folder gets a settings file of its own.", command("pixi run watch-folder input/line2 \\\n  --processor blob_detection")],
      ["Restart the pipeline."],
    ),
    guide(
      "Add a processor",
      ["Create it. It works right away and measures the size of a file.", command("pixi run new-processor part_size \\\n  --folder input/parts")],
      ["Write your measurement in ", h("code", null, "src/algorithms/part_size.py"), " and its settings in ", h("code", null, `${root}/algorithms/part_size.toml`), "."],
      ["Restart the pipeline and the dashboard."],
    ),
  );

const unusedTable = (processors) =>
  table(
    "Processors without a folder",
    [
      { name: "Processor", cell: ({ name, version }) => [processorLink(name), " ", h("span", { class: "muted" }, version)] },
      { name: "What it does", cell: ({ description }) => h("span", { class: "muted" }, description) },
    ],
    processors,
  );

const generalTable = (settings, root) =>
  table(
    "Pipeline and connections",
    [
      { name: "Setting", cell: ({ name, meaning }) => [h("div", { class: "setting" }, breakable(name)), h("div", { class: "muted" }, meaning)] },
      { name: "Value", cell: ({ value }) => h("span", { class: "value" }, written(value)) },
      { name: "Set in", wide: true, cell: source(root) },
    ],
    settings,
    "settings",
  );

const source = (root) =>
  ({ file, variable, from_environment: isFromEnvironment }) => [
    h("code", null, isFromEnvironment ? variable : `${root}/${file}`),
    variable && h("div", { class: "muted aside" }, isFromEnvironment ? "from the environment, which wins over the file" : `or ${variable} in the environment`),
  ];
