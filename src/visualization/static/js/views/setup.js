/** What is configured, does the pipeline use it, how do I change it, who changed it, and who may? */

import { failure, get } from "../api.js";
import { h } from "../dom.js";
import { block, breakable, choice, empty, heading, loading, notice, processorLink, table } from "../parts.js";
import { address } from "../router.js";
import { currentUser, editLink, mayEdit, mayManage, mayReadLog, needsEditor, signInLink } from "../session.js";
import { logTable } from "../log.js";
import { folderTable, problems, state, written } from "../setup.js";
import { settingsForm } from "../settingsform.js";
import { users } from "./users.js";

const KINDS = [["settings", "Settings"], ["users", "Users and sign-ins"]];

export const title = ({ view }) => ({ log: "Log", users: "Users" })[view] ?? "Setup";

export function load({ view, kind = "settings", before }) {
  const user = currentUser();
  // Without a user there would be nothing but a refusal.
  const ifAllowed = (isAllowed, path, params) => user.then((found) => (isAllowed(found) ? get(path, params) : null));
  if (view === "log") return { user, log: ifAllowed(mayReadLog, "log", { kind, before }) };
  if (view === "users") return { user, users: ifAllowed(mayManage, "users") };
  return { user, setup: get("setup") };
}

export function render(parts, params) {
  const { user } = parts;
  const { view = "", edit } = params;
  if (edit) return editing(parts);
  const views = [["", "Settings"], ["log", "Log"], ...(mayManage(user) || view === "users" ? [["users", "Users"]] : [])];
  const head = heading("Setup", choice("Parts of the setup", views, view, (value) => address("setup", { view: value })));
  if (view === "log") return [head, log(parts, params)];
  if (view === "users") return [head, user === undefined ? loading() : mayManage(user) ? users(parts.users, user) : h("p", { class: "empty" }, user ? "Only administrators can manage users." : [signInLink("Sign in"), " as an administrator to manage users."])];
  return [head, settings(parts)];
}

function settings({ setup: result, user }) {
  if (!result) return loading();
  if (!result.ok) return notice(failure(result, "The settings are"));
  const { data } = result;
  const unused = data.processors.filter(({ folders }) => !folders.length);
  return [
    h("section", { class: "block intro", "aria-label": "State" }, state(data), problems(data)),
    data.folders.length > 0 && block("Folders and their processors", folderTable(data.folders, data.root), data.notes.map(({ message }) => h("p", { class: "muted aside" }, message))),
    block("Change it", guides(data.root)),
    unused.length > 0 && block("Processors without a folder", unusedTable(unused)),
    block(["Pipeline and connections", editLink(user, address("setup", { edit: "pipeline" }))], generalTable(data.general, data.root)),
  ];
}

/** Connections are not in the form: whoever changes them decides where passwords are sent. */
function editing({ setup, user }) {
  const head = heading("Edit the pipeline", null, h("a", { href: address("setup") }, "Setup"));
  if (!setup || user === undefined) return [head, loading()];
  if (!setup.ok) return [head, notice(failure(setup, "The settings are"))];
  if (!mayEdit(user)) return [head, needsEditor(user)];
  const editable = setup.data.general.filter(({ limits, from_environment: isFromEnvironment }) => limits && !isFromEnvironment);
  const files = [...new Set(editable.map(({ file }) => file))].map((file) => ({ file, settings: editable.filter((one) => one.file === file) }));
  return [
    head,
    block(null, settingsForm({ files, root: setup.data.root, back: address("setup") }), h("p", { class: "muted aside" }, "Addresses and passwords of Kafka, the storage and Prometheus can only be changed in the files.")),
  ];
}

function log({ user, log: result }, { kind = "settings", before }) {
  if (user === undefined) return loading();
  if (!mayReadLog(user)) return h("p", { class: "empty" }, signInLink("Sign in"), " to read who changed what.");
  const kinds = mayManage(user) && h("div", { class: "bar" }, choice("Kind of entries", KINDS, kind, (value) => address("setup", { view: "log", kind: value === "settings" ? null : value })));
  if (!result) return [kinds, loading()];
  if (!result.ok) return [kinds, notice(failure(result, "The log is"))];
  const { entries, more } = result.data;
  const page = (text, id) => h("a", { class: "button", href: address("setup", { view: "log", kind: kind === "settings" ? null : kind, before: id }) }, text);
  return [
    kinds,
    entries.length ? block(null, logTable(entries), (more || before) && h("p", { class: "actions" }, before && page("Newest"), more && page("Older", entries.at(-1).id))) : empty("Nothing was changed yet."),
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
      ["Open the processor and choose Edit. Or edit its settings file, and check it.", command("pixi run check-setup")],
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

const generalTable = (rows, root) =>
  table(
    "Pipeline and connections",
    [
      { name: "Setting", cell: ({ name, meaning }) => [h("div", { class: "setting" }, breakable(name)), h("div", { class: "muted" }, meaning)] },
      { name: "Value", cell: ({ value }) => h("span", { class: "value" }, written(value)) },
      { name: "Set in", wide: true, cell: source(root) },
    ],
    rows,
    "settings",
  );

const source = (root) =>
  ({ file, variable, from_environment: isFromEnvironment }) => [
    h("code", null, isFromEnvironment ? variable : `${root}/${file}`),
    variable && h("div", { class: "muted aside" }, isFromEnvironment ? "from the environment, which wins over the file" : `or ${variable} in the environment`),
  ];
