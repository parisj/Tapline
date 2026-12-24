/** Changes settings. Only what was changed is sent, with the value that was shown, so that nobody is overwritten. */

import { refusal, send } from "./api.js";
import { h } from "./dom.js";
import { choose, form } from "./forms.js";
import { breakable } from "./parts.js";
import { announceChange } from "./session.js";
import { written } from "./setup.js";
import { comparison } from "./trial.js";

/** Turns what was typed into a value. What is not a number stays a text, and the server says what is wrong with it. */
export function read(text, { kind, words = [] }) {
  const typed = text.trim();
  if (kind === "boolean") return typed === "true";
  if (kind === "text") return text;
  if (kind === "list") return typed.split(/[\s,]+/).filter(Boolean);
  if (words.includes(typed) || typed === "" || !Number.isFinite(Number(typed))) return typed;
  return Number(typed);
}

const isSame = (one, other) => JSON.stringify(one) === JSON.stringify(other);

/** files: [{ file, settings }]. All of it is saved, or nothing. */
export function settingsForm({ files, root, back, note, trial }) {
  const rows = files.flatMap(({ file, settings }) => settings.filter(({ limits }) => limits).map((setting) => row(file, setting, () => update())));
  const reason = h("input", { id: "reason", maxlength: 500, autocomplete: "off" });
  const changed = () => rows.filter((one) => !isSame(one.value(), one.setting.value));

  const save = () => {
    for (const one of rows) one.say("");
    const changes = changed().map((one) => ({ file: one.file, name: one.setting.name, before: one.setting.value, after: one.value() }));
    return send("POST", "settings", { reason: reason.value, changes });
  };

  const result = h("div");
  const tryIt = trial && h("button", { class: "button", type: "button", onclick: () => attempt() }, "Try it");

  /** Runs the processor with the new values. trial: { processor, folder } */
  async function attempt() {
    for (const one of rows) one.say("");
    tryIt.disabled = true;
    result.replaceChildren(h("p", { class: "muted", role: "status" }, "Trying it on the newest files. This can take a minute."));
    const changes = Object.fromEntries(changed().map((one) => [one.setting.name, one.value()]));
    const answer = await send("POST", "trial", { ...trial, changes });
    result.replaceChildren(answer.ok ? comparison(answer.data) : h("p", { class: "danger", role: "alert" }, refusal(answer)));
    update();
  }

  const { element, button } = form(
    {
      label: "Settings",
      action: "Save",
      cancel: back,
      more: tryIt,
      onsend: save,
      ondone: () => {
        location.hash = back;
        announceChange();
      },
      onrefused: ({ data }) => {
        for (const one of rows) one.say(data?.problems?.[`${one.file} ${one.setting.name}`] ?? "");
        element.querySelector("[aria-invalid]")?.focus();
      },
    },
    note && h("p", { class: "warning" }, note),
    files.map((one) => part(one, root, rows)),
    h("div", { class: "field reason" }, h("label", { for: "reason" }, "Reason"), reason, h("p", { class: "muted aside" }, "Optional. It is kept in the log together with your name and the old values.")),
  );
  element.append(result);

  function update() {
    const count = changed().length;
    button.textContent = count ? `Save ${count} ${count === 1 ? "change" : "changes"}` : "Save";
    button.disabled = count === 0;
    if (tryIt) tryIt.disabled = count === 0;
  }
  update();
  return element;
}

function part({ file, settings }, root, rows) {
  const elsewhere = settings.filter(({ limits }) => !limits).map(({ name }) => name);
  return [
    h("p", { class: "muted" }, h("code", null, `${root}/${file}`)),
    h("div", { class: "fields" }, rows.filter((one) => one.file === file).map((one) => one.element)),
    elsewhere.length > 0 && h("p", { class: "muted aside" }, `Can only be changed in the file: ${elsewhere.join(", ")}.`),
  ];
}

function row(file, setting, onchange) {
  const { name, meaning, default: standard, limits } = setting;
  const id = `setting-${file}-${name}`.replace(/[^\w-]/g, "-");
  const props = { id, "aria-describedby": `${id}-hint ${id}-problem`, oninput: changedByReader };
  const options = limits.kind === "boolean" ? ["true", "false"] : limits.choices;
  const input = options.length
    ? choose(props, options.map((value) => [value, value]), written(setting.value))
    : h("input", { ...props, value: Array.isArray(setting.value) ? setting.value.join(", ") : String(setting.value), inputmode: ["whole", "number"].includes(limits.kind) && !limits.words.length ? "decimal" : "text", autocomplete: "off", spellcheck: "false" });
  const problem = h("p", { class: "danger", id: `${id}-problem` });
  const element = h(
    "div",
    { class: "row" },
    h("label", { for: id }, h("span", null, meaning || breakable(name)), meaning && h("span", { class: "setting muted" }, breakable(name))),
    h("div", null, input, h("p", { class: "muted aside", id: `${id}-hint` }, hint(standard, limits)), problem),
  );
  const one = {
    file,
    setting,
    element,
    value: () => read(input.value, limits),
    say(text) {
      const short = text.startsWith(`${name} `) ? text.slice(name.length + 1) : text; // The name stands next to it.
      problem.textContent = short && short[0].toUpperCase() + short.slice(1);
      if (text) input.setAttribute("aria-invalid", "true");
      else input.removeAttribute("aria-invalid");
    },
  };
  function changedByReader() {
    element.classList.toggle("is-changed", !isSame(one.value(), one.setting.value));
    onchange();
  }
  return one;
}

/** The default, and what is allowed. */
export function hint(standard, { low, high, words }) {
  const range = low !== null && high !== null ? `${low} to ${high}` : low !== null ? `at least ${low}` : high !== null ? `at most ${high}` : "";
  const allowed = [range, ...words].filter(Boolean).join(", or ");
  return [standard !== null && `Default ${written(standard)}`, allowed && allowed[0].toUpperCase() + allowed.slice(1)].filter(Boolean).join(". ");
}
