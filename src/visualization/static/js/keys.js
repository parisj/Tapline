/** The keys that work everywhere: search, from file to file, and closing what is open. */

const TYPING = "input, select, textarea, [contenteditable]";
const STEPS = { ArrowDown: 1, j: 1, ArrowUp: -1, k: -1 };

/** What a key press asks for: "search", "leave", a step of 1 or -1, or null. isTyping: the key belongs to a field. */
export function meaning({ key, metaKey, ctrlKey, altKey, shiftKey }, isTyping) {
  if ((metaKey || ctrlKey) && !altKey && !shiftKey && key.toLowerCase() === "k") return "search";
  if (metaKey || ctrlKey || altKey) return null;
  if (key === "Escape") return "leave";
  if (isTyping) return null;
  if (key === "/") return "search";
  return shiftKey ? null : (STEPS[key] ?? null);
}

/** step(by) returns whether there was something to step through. If not, the key scrolls the page as always. */
export function listenToKeys({ search, step, leave }) {
  addEventListener("keydown", (event) => {
    if (event.defaultPrevented || document.querySelector("dialog[open]")) return;
    const asked = meaning(event, Boolean(event.target.closest?.(TYPING)));
    if (asked === "search") {
      event.preventDefault();
      search();
    } else if (asked === "leave") leave();
    else if (asked && !event.target.closest?.("pre") && step(asked)) event.preventDefault();
  });
}
