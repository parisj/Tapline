/** Finds pages, processors, settings, metrics and files from everywhere, with the keyboard alone. */

import { get } from "./api.js";
import { h } from "./dom.js";
import { ago, words } from "./format.js";
import { nameOf } from "./file.js";
import { address } from "./router.js";

const MOST = 6; // per group
const PAUSE_MS = 150;
const SHORTEST = 2; // letters before files are asked for

/** Names are found as they are read and as they are written in the code. */
const plain = (text) => text.toLowerCase().replaceAll("_", " ").trim();
const begins = (name, text) => plain(name).startsWith(plain(text));

/** The groups that have something, those with a name that begins with the text first. */
export const ordered = (groups, text) =>
  groups
    .filter(([, entries]) => entries.length)
    .map((group) => [begins(group[1][0].name, text) ? 0 : 1, group])
    .sort(([a], [b]) => a - b)
    .map(([, group]) => group);

/** Entries that have every word of the text, those that begin with it first. */
export function matching(entries, text) {
  const wanted = plain(text).split(/\s+/).filter(Boolean);
  const at = ({ name, more = "" }) => {
    const all = plain(`${name} ${more}`);
    if (!wanted.every((word) => all.includes(word))) return null;
    return begins(name, text) ? 0 : 1;
  };
  return entries
    .map((entry) => [at(entry), entry])
    .filter(([rank]) => rank !== null)
    .sort(([a], [b]) => a - b)
    .map(([, entry]) => entry);
}

/** What can be known before anything is typed: [[group, entries], ...] */
export function known(pages, { metrics = [], folders = [], processors = [] }) {
  return [
    ["Pages", pages],
    ["Processors", processors.filter(({ folders: own }) => own.length).map(({ name }) => ({ name: words(name), more: name, href: address("processors", { processor: name }) }))],
    [
      "Settings",
      folders.flatMap(({ processor, settings }) =>
        settings.map(({ name, meaning }) => ({ name, more: `${meaning ?? ""} ${processor}`, note: words(processor), href: address("processors", { processor, tab: "settings" }) })),
      ),
    ],
    ["Stations", folders.length > processors.filter(({ folders: own }) => own.length).length ? folders.filter(({ processor }) => processor).map(({ key, path, processor }) => ({ name: path.split("/").at(-1) ? words(path.split("/").at(-1)) : key, more: `${key} ${path} ${processor}`, note: words(path.split("/").at(-2) ?? ""), href: address("processors", { processor, station: key }) })) : []],
    [
      "Metrics",
      metrics.map(({ metric_name: name, processor_name: processor, processor_version: version }) => ({ name: words(name), more: `${name} ${processor}`, note: words(processor), href: address("metrics", { metric: name, processor, version }) })),
    ],
  ];
}

const asEntry = (file) => ({ name: nameOf(file), note: file.state === "failed" ? "Failed" : ago(file.at), href: address("files", { file: file.task_id }) });

/** pagesOf: returns the entries of the navigation the reader may see */
export function createSearch(pagesOf) {
  const input = h("input", { type: "text", placeholder: "Search", "aria-label": "Search", role: "combobox", "aria-expanded": "true", "aria-controls": "found", "aria-autocomplete": "list", autocomplete: "off", spellcheck: "false" });
  const found = h("div", { id: "found", role: "listbox", "aria-label": "Results" });
  const dialog = h("dialog", { class: "search", "aria-label": "Search" }, input, found);
  let groups = [];
  let files = [];
  let timer;
  let turn = 0;

  const options = () => [...found.querySelectorAll("[role=option]")];
  const chosen = () => found.querySelector("[aria-selected=true]");

  function choose(option) {
    chosen()?.setAttribute("aria-selected", "false");
    option?.setAttribute("aria-selected", "true");
    option?.scrollIntoView({ block: "nearest" });
    if (option) input.setAttribute("aria-activedescendant", option.id);
    else input.removeAttribute("aria-activedescendant");
  }

  function draw() {
    const text = input.value.trim();
    const isOpen = text !== "";
    const shown = ordered([...groups.filter(([name]) => isOpen || ["Pages", "Processors"].includes(name)).map(([name, entries]) => [name, matching(entries, text).slice(0, isOpen ? MOST : entries.length)]), ["Files", isOpen ? files : []]], text);
    let n = 0;
    found.replaceChildren(
      ...(shown.length
        ? shown.map(([name, entries]) =>
            h(
              "div",
              { role: "group", "aria-label": name },
              h("h2", { "aria-hidden": "true" }, name),
              entries.map((entry) => h("a", { id: `found-${n++}`, role: "option", "aria-selected": "false", tabindex: "-1", href: entry.href }, h("span", null, entry.name), entry.note && h("span", { class: "muted" }, entry.note))),
            ),
          )
        : [h("p", { class: "muted" }, "Nothing found")]),
    );
    choose(options()[0]);
  }

  async function askForFiles() {
    const text = input.value.trim();
    turn += 1;
    const mine = turn;
    if (text.length < SHORTEST) {
      files = [];
      return;
    }
    const { data } = await get("files", { search: text, limit: MOST });
    if (mine !== turn) return; // More was typed since.
    files = (data?.files ?? []).map(asEntry);
    draw();
  }

  async function open() {
    if (dialog.open) return;
    input.value = "";
    files = [];
    groups = known(pagesOf(), {});
    document.body.append(dialog); // Only while it is open, so that the page has no field nobody sees.
    dialog.showModal();
    draw();
    const [setup, metrics] = await Promise.all([get("setup"), get("metrics")]);
    groups = known(pagesOf(), { processors: setup.data?.processors, folders: setup.data?.folders, metrics: metrics.data?.metrics });
    if (dialog.open) draw();
  }

  input.addEventListener("input", () => {
    draw();
    clearTimeout(timer);
    timer = setTimeout(askForFiles, PAUSE_MS);
  });
  dialog.addEventListener("keydown", (event) => {
    const all = options();
    const by = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (by) choose(all[(all.indexOf(chosen()) + by + all.length) % all.length]);
    else if (event.key === "Enter") chosen()?.click();
    else return;
    event.preventDefault();
  });
  dialog.addEventListener("click", ({ target }) => (target === dialog || target.closest("a")) && dialog.close());
  dialog.addEventListener("close", () => dialog.remove());
  return open;
}
