/** How is the pipeline set up, and does it run with that? Processors have pages of their own. */

import { failure, get } from "../api.js";
import { h } from "../dom.js";
import { breakable, empty, heading, loading, notice, part, table } from "../parts.js";
import { address } from "../router.js";
import { currentUser, denied, editLink, includes } from "../session.js";
import { problems, state, written } from "../setup.js";
import { settingsForm } from "../settingsform.js";
import { addClient, addFolder, client as clientParts, clientKey, clientTable, folderTable, lastProblem } from "../sources.js";

export const title = () => "Pipeline";

export function load({ client, add }) {
  const user = currentUser();
  const isNeeded = client && !add;
  return { setup: get("setup"), user, ...(isNeeded && { key: user.then((found) => (includes(found, "developer") ? clientKey() : null)) }) };
}

const TITLES = { folder: "Add a folder", client: "Add a client" };

export function render({ setup: result, user, key }, { edit, add, client }) {
  const below = (edit && "Edit") || TITLES[add] || client;
  const head = below ? heading(below, null, h("a", { href: address("pipeline") }, "Pipeline")) : heading("Pipeline");
  // A form is drawn once everything is there. Drawing it again would empty it.
  if (!result || (below && user === undefined)) return [head, loading()];
  if (!result.ok) return [head, notice(failure(result, "The settings are"))];
  const { data } = result;
  if (edit) return [head, includes(user, "editor") ? editing(data) : denied(user, "editor", "change settings")];
  if (add) return [head, includes(user, "developer") ? (add === "client" ? addClient() : addFolder(data, client)) : denied(user, "developer", "add folders and clients")];
  if (client) {
    const found = data.clients.find(({ name }) => name === client);
    if (!found) return [head, empty("There is no such client any more.")];
    return [head, lastProblem(), clientParts(found, data.folders.filter((folder) => folder.client === client), key, user)];
  }
  const addLink = (what, text) => includes(user, "developer") && h("a", { class: "button", href: address("pipeline", { add: what }) }, text);
  const [behaviour, connections] = [true, false].map((isEditable) => data.general.filter(({ limits }) => Boolean(limits) === isEditable));
  return [
    head,
    part("State", [h("p", null, "The pipeline reads its files when it starts. After a change, restart it."), h("p", null, "They are in ", h("code", null, data.root), ".")], state(data), problems(data)),
    part(
      "Folders",
      [h("p", null, "Every new file in a folder goes to its processor. A folder can be on this machine or on a client."), addLink("folder", "Add a folder")],
      lastProblem(),
      data.folders.length > 0 && folderTable(data.folders, user),
      data.notes.map(({ message }) => h("p", { class: "muted aside" }, message)),
    ),
    part(
      "Clients",
      [h("p", null, "Other devices whose folders are watched, such as the computer next to a camera."), addLink("client", "Add a client")],
      data.clients.length ? clientTable(data.clients) : h("p", { class: "muted" }, "None yet. All folders are on this machine."),
    ),
    part("Behaviour", [h("p", null, "When files are used, how many at the same time, and how often results are summed up."), editLink(user, address("pipeline", { edit: "behaviour" }))], generalTable("Behaviour", behaviour)),
    part("Connections", h("p", null, "Only in the files: whoever changes an address decides where passwords are sent."), generalTable("Connections", connections)),
  ];
}

function editing({ general, root }) {
  const editable = general.filter(({ limits, from_environment: isFromEnvironment }) => limits && !isFromEnvironment);
  const files = [...new Set(editable.map(({ file }) => file))].map((file) => ({ file, settings: editable.filter((one) => one.file === file) }));
  return part("Behaviour", h("p", null, "Used after the next restart of the pipeline."), settingsForm({ files, root, back: address("pipeline") }));
}

const generalTable = (label, rows) =>
  table(
    label,
    [
      { name: "Setting", cell: ({ name, meaning }) => [h("div", null, meaning), h("div", { class: "setting muted" }, breakable(name))] },
      { name: "Value", cell: ({ value }) => h("span", { class: "value" }, written(value)) },
      { name: "Set in", wide: true, cell: source },
    ],
    rows,
    "settings",
  );

const source = ({ file, variable, from_environment: isFromEnvironment }) => [
  h("code", { class: "muted" }, isFromEnvironment ? variable : file),
  variable && h("div", { class: "muted aside" }, isFromEnvironment ? "from the environment, which wins over the file" : `or ${variable}`),
];

