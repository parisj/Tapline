/** Where files come from: folders on this machine and on other devices, and the forms to add them. */

import { get, refusal, send } from "./api.js";
import { h } from "./dom.js";
import { choose, field, form } from "./forms.js";
import { UNKNOWN } from "./format.js";
import { breakable, copyable, loading, part, processorLink, table } from "./parts.js";
import { address } from "./router.js";
import { announceChange, includes } from "./session.js";
import { changed } from "./setup.js";

const STATE = { true: ["up", "Connected"], false: ["down", "Not reachable"] };

/** What went wrong with the last button. It goes away with the next one, or with the page. */
let problem = null;
let checked = {};
addEventListener("hashchange", () => (problem = null));

async function act(method, path, body = {}) {
  const answer = await send(method, path, { reason: "", ...body });
  problem = answer.ok ? null : refusal(answer);
  announceChange();
}

export const lastProblem = () => problem && h("p", { class: "danger", role: "alert" }, problem);

export function folderTable(folders, user) {
  const mayRemove = includes(user, "developer") && folders.length > 1;
  return table(
    "Folders",
    [
      {
        name: "Folder",
        cell: ({ path, client, remote_path: remote }) =>
          client ? [h("div", { class: "mono" }, breakable(remote)), h("div", { class: "muted aside" }, "on ", h("a", { class: "link", href: address("pipeline", { client }) }, client))] : h("span", { class: "mono" }, breakable(path)),
      },
      { name: "Processor", cell: ({ processor, version }) => (processor ? [processorLink(processor), " ", h("span", { class: "muted" }, version)] : h("span", { class: "danger" }, "None")) },
      { name: "Settings changed", num: true, wide: true, cell: ({ settings }) => (settings.length ? `${changed(settings).length} of ${settings.length}` : UNKNOWN) },
      ...(mayRemove
        ? [
            {
              name: "",
              num: true,
              cell: ({ key, path }) =>
                h("button", { class: "button", type: "button", "aria-label": `Stop watching ${path}`, onclick: () => confirm(`Stop watching ${path}? Its files, settings and results stay.`) && act("DELETE", `folders/${encodeURIComponent(key)}`) }, "Stop"),
            },
          ]
        : []),
    ],
    folders,
  );
}

const state = ({ is_up: isUp, folders }) => {
  const [look, text] = STATE[isUp] ?? ["", folders.length ? "Unknown until the pipeline looks" : "No folder yet"];
  return h("span", { class: `state ${look}` }, h("i"), h("span", null, text));
};

export const clientTable = (clients) =>
  table(
    "Clients",
    [
      { name: "Client", cell: ({ name }) => h("a", { class: "link", href: address("pipeline", { client: name }) }, name) },
      { name: "Address", cell: ({ address: at, port }) => h("span", { class: "mono" }, port === 22 ? at : `${at}, port ${port}`) },
      { name: "State", cell: state },
      { name: "Folders", num: true, wide: true, cell: ({ folders }) => folders.length },
    ],
    clients,
  );

const text = (id, props) => h("input", { id, autocomplete: "off", autocapitalize: "none", spellcheck: "false", ...props });

/** where: the client that is chosen already, when the reader comes from its page */
export function addFolder({ clients, processors }, where = "") {
  const place = choose({ id: "place", onchange: () => update() }, [["", "This machine"], ...clients.map(({ name, address: at }) => [name, `${name} (${at})`])], where);
  const path = text("path", { maxlength: 500 });
  // Those that are in use come first.
  const names = [...new Set([...processors].sort((a, b) => b.folders.length - a.folders.length).map(({ name }) => name))];
  const processor = choose({ id: "processor" }, names.map((name) => [name, name]), names[0]);
  const reason = h("input", { id: "reason", maxlength: 500, autocomplete: "off" });
  const hint = h("p", { class: "muted aside" });
  function update() {
    path.placeholder = place.value ? "/home/camera/scans" : "input/parts";
    hint.textContent = place.value ? "The whole path on the client. New files are copied from there, and nothing is changed there." : "Below input, such as input/parts. It is made when it is missing.";
  }
  update();
  return part(
    "New folder",
    [
      h("p", null, "Every new file in it goes to the processor."),
      h("p", null, "Is the folder on another device? ", h("a", { class: "link", href: address("pipeline", { add: "client" }) }, "Add the device as a client"), " first."),
    ],
    form(
      {
        label: "New folder",
        action: "Add the folder",
        cancel: address("pipeline"),
        onsend: () => send("POST", "folders", { client: place.value, path: path.value.trim(), processor: processor.value, reason: reason.value }),
        ondone: () => {
          location.hash = address("pipeline");
          announceChange();
        },
      },
      field("Where it is", place),
      h("div", { class: "field" }, h("label", { for: "path" }, "Folder"), path, hint),
      field("Processor", processor),
      field("Reason", reason, "Optional. It is kept in the log together with your name."),
    ).element,
  );
}

export function addClient() {
  const name = text("client-name", { maxlength: 40, placeholder: "line_pc" });
  const at = text("client-address", { maxlength: 253, placeholder: "192.168.1.30", inputmode: "url" });
  const user = text("client-user", { maxlength: 64, placeholder: "camera" });
  const port = text("client-port", { maxlength: 5, value: "22", inputmode: "numeric" });
  return part(
    "New client",
    [
      h("p", null, "A client is another device whose folders are watched. Tapline connects to it over SSH, reads new files and never changes anything there."),
      h("p", null, "Nothing has to be installed on it, but SSH has to be switched on. On Linux that is the service sshd, on a Mac Remote Login, on Windows the OpenSSH Server."),
    ],
    form(
      {
        label: "New client",
        action: "Add the client",
        cancel: address("pipeline"),
        onsend: () => send("POST", "clients", { name: name.value.trim(), address: at.value.trim(), user: user.value.trim(), port: Number(port.value) || 0, reason: "" }),
        ondone: () => {
          location.hash = address("pipeline", { client: name.value.trim() });
          announceChange();
        },
      },
      field("IP address", at, "Or its name in the network."),
      field("Name", name, "How you want to call it here. Small letters, digits and _."),
      field("User", user, "Someone on that device who may read the folder."),
      field("Port of SSH", port),
    ).element,
  );
}

/** One client: how to let Tapline in, whether it works, and its folders. */
export function client(found, folders, key, user) {
  const { name, address: at, port, user: login, fingerprint } = found;
  const isDeveloper = includes(user, "developer");
  const result = checked[name];
  const check = async (event) => {
    event.target.disabled = true;
    const answer = await send("POST", `clients/${encodeURIComponent(name)}/check`);
    checked = { ...checked, [name]: answer.ok ? answer.data : { is_connected: false, message: refusal(answer) } };
    announceChange();
  };
  return [
    part(
      "Connection",
      [h("p", null, "The fingerprint is what the device showed when it was added. If it ever shows another one, Tapline does not connect.")],
      h("dl", { class: "facts" }, fact("Address", port === 22 ? at : `${at}, port ${port}`), fact("User", login), fact("Fingerprint", fingerprint)),
    ),
    isDeveloper &&
      part(
        "Let Tapline in",
        [h("p", null, "Once, on the client, signed in as ", h("code", null, login), "."), h("p", null, "With this key Tapline can read files there, and do nothing else.")],
        !key ? loading() : key.ok ? [h("p", null, "On Linux and Mac:"), copyable(`mkdir -p ~/.ssh && echo '${key.data.public_key}' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys`), h("p", null, "On Windows, add this line to the file ", h("code", null, "C:\\Users\\", login, "\\.ssh\\authorized_keys"), ":"), copyable(key.data.public_key)] : h("p", { class: "danger" }, "The key cannot be shown. Look into the log of the dashboard."),
        h("div", { class: "actions" }, h("button", { class: "button main", type: "button", onclick: check }, "Check the connection"), result && h("p", { class: result.is_connected ? "good" : "danger", role: "status" }, result.message, result.is_connected ? "" : ".")),
      ),
    part(
      "Folders",
      h("p", null, "New files are copied and processed like all others. Their copies are below ", h("code", null, "input"), "."),
      folders.length ? folderTable(folders, null) : h("p", { class: "muted" }, "None yet."),
      isDeveloper && h("p", null, h("a", { class: "button", href: address("pipeline", { add: "folder", client: name }) }, "Add a folder")),
    ),
    isDeveloper && !folders.length && part("Remove", h("p", null, "The device itself is not touched."), h("p", null, h("button", { class: "button", type: "button", onclick: () => removeClient(name) }, `Remove ${name}`))),
  ];
}

async function removeClient(name) {
  const answer = await send("DELETE", `clients/${encodeURIComponent(name)}`, { reason: "" });
  if (answer.ok) location.hash = address("pipeline");
  else problem = refusal(answer);
  announceChange();
}

const fact = (name, content) => h("div", null, h("dt", { class: "muted" }, name), h("dd", { class: "mono" }, content));

export const clientKey = () => get("clients");
