/** Forms: a labelled field, and sending with the reason shown when the server refuses. */

import { refusal } from "./api.js";
import { h } from "./dom.js";

let fields = 0;

/** A field with its label, and a place for what is wrong with it. ``box`` holds the input and what belongs to it. */
export function field(label, input, hint, box = input) {
  const id = input.id || `field-${(fields += 1)}`;
  input.id = id;
  const problem = h("p", { class: "danger", id: `${id}-problem`, role: "alert" });
  input.setAttribute("aria-describedby", problem.id);
  return h("div", { class: "field" }, h("label", { for: id }, label), box, hint && h("p", { class: "muted aside" }, hint), problem);
}

export const choose = (props, options, chosen) =>
  h("select", props, options.map(([value, text]) => h("option", { value, selected: value === chosen }, text)));

/** onsend() returns the answer of the server; ondone(data) follows when it agreed, onrefused(answer) when it did not. */
export function form({ label, action, onsend, ondone, onrefused, cancel, more }, ...content) {
  const problem = h("p", { class: "danger", role: "alert" });
  const button = h("button", { class: "button main", type: "submit" }, action);
  const element = h(
    "form",
    {
      class: "form",
      "aria-label": label,
      novalidate: true,
      onsubmit: async (event) => {
        event.preventDefault();
        if (button.disabled) return;
        button.disabled = true; // Pressing twice must not send twice.
        problem.textContent = "";
        const answer = await onsend();
        button.disabled = false;
        if (answer.ok) return ondone(answer.data);
        problem.textContent = refusal(answer);
        onrefused?.(answer);
      },
    },
    content,
    h("div", { class: "actions" }, button, more, cancel && h("a", { class: "button", href: cancel }, "Cancel"), problem),
  );
  return { element, button };
}
