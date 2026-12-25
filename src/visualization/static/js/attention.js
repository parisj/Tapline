/** What needs somebody, the most urgent first: where, what, since when and why. */

import { h } from "./dom.js";
import { count, plural, words } from "./format.js";
import { address } from "./router.js";

/** Everything that is wrong, with what the machine itself and its services report in front. */
export function problems({ attention = [], load = {} }, services = []) {
  const down = services.filter(({ state }) => state === "down").map(({ name }) => ({ kind: "service", name, stations: [] }));
  const behind = load.behind_minutes ? [{ kind: "behind", stations: [], waiting: load.waiting, minutes: load.behind_minutes }] : [];
  return [...down, ...behind, ...attention];
}

const place = (one) => (one.scope === "station" ? words(one.name) : one.scope === "all" ? "The facility" : words(one.name));

/** What is said about each kind: [where, what, more] */
const SAID = {
  service: (one) => [one.name, "Does not answer"],
  behind: (one) => ["All files", "Files come faster than they are finished", `${count(one.waiting)} are waiting, ${Math.round(one.minutes)} min of work`],
  unreachable: (one) => [one.name, "Cannot be reached"],
  silent: (one) => [place(one), "No files"],
  failing: (one) => [place(one), `${count(one.failed)} of ${plural(one.files, "file")} failed`, one.reason],
};

export const said = (one) => SAID[one.kind](one);

/** What is about the machine and not about a station has no row in the table, so it stands above it. */
export const ofTheMachine = (all) =>
  all
    .filter(({ kind }) => ["service", "behind"].includes(kind))
    .map((one) => {
      const [where, what, more] = said(one);
      return h("a", { class: "machine", href: address("system") }, h("strong", null, where), h("span", { class: "danger" }, what), more && h("span", { class: "muted" }, more));
    });
