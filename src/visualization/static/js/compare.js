/** One metric in every folder, on one scale, so that the folders can be held against each other. */

import { h } from "./dom.js";
import { axis, count, number, percent, plural, words } from "./format.js";
import { ranked, total } from "./shares.js";
import { linear, ticks } from "./scale.js";
import { to } from "./signals.js";

const TICKS = 4;
const MOST_NAMES = 3;

const isNumeric = ({ folders }) => folders.some(({ mean }) => mean !== null);
const isRate = ({ aggregation_types: types }) => types.includes("RATE") && !types.includes("STATS");

/** The scale all groups share: from the lowest to the highest value, or from none to all for a share. */
export function scaleOf(groups) {
  const numeric = groups.filter(isNumeric);
  if (!numeric.length) return null;
  if (numeric.every(isRate)) return [0, 0.25, 0.5, 0.75, 1];
  const known = numeric.flatMap(({ folders }) => folders).filter(({ mean }) => mean !== null);
  return ticks(Math.min(...known.map(({ min }) => min)), Math.max(...known.map(({ max }) => max)), TICKS);
}

/** How far a folder is from the middle of its group, as a share of it: "+12 %". */
export function distance(mean, middle) {
  if (mean === null || !middle) return null;
  const share = (mean - middle) / Math.abs(middle);
  if (Math.abs(share) < 0.005) return "0 %";
  return `${share > 0 ? "+" : "\u2212"}${Math.abs(share * 100).toPrecision(Math.abs(share) < 0.1 ? 1 : 2)} %`;
}

/** known: the folders with their names and groups, by key. */
export function comparison(groups, known, { metric }) {
  const shown = groups.filter(({ folders }) => folders.length);
  if (!shown.length) return null;
  const scale = scaleOf(shown);
  return h("div", { class: "comparison" }, shown.map((group) => (isNumeric(group) ? numbers(group, scale, known, metric, shown.length > 1) : tallies(group, known, metric))));
}

const title = ({ processor_name: processor, processor_version: version, folders }) => h("h3", null, words(processor), h("span", { class: "muted" }, ` ${version}, ${plural(folders.length, "folder")}`));

function place({ folder: key, differs }, known, metric) {
  const folder = known.get(key);
  const name = words(folder?.name ?? key);
  return [
    { class: "compared", href: to({ metric, folder: key }), "aria-label": `${name}${differs ? ", differs from the others" : ""}` },
    h("span", { class: "compared-name" }, h("span", { class: differs && "hot" }, name), folder?.group && h("span", { class: "muted" }, words(folder.group))),
  ];
}

function numbers(group, scale, known, metric, hasTitle) {
  const rate = isRate(group);
  const text = rate ? percent : number;
  const along = linear([scale[0], scale.at(-1)], [0, 100]);
  const name = rate ? percent : axis(scale);
  const at = (element, styles) => (Object.assign(element.style, styles), element);
  const middle = () => at(h("i", { class: "middle" }), { left: `${along(group.middle)}%` });
  return h(
    "section",
    { "aria-label": words(group.processor_name) },
    hasTitle && title(group),
    h(
      "div",
      { class: "compared compared-names muted" },
      h("span", null, "Place"),
      h("span", { class: "scale-of-values" }, scale.map((value) => at(h("span", null, name(value)), { left: `${along(value)}%` }))),
      h("span", null, rate ? "Share" : "Mean"),
      h("span", null, "To the median"),
      h("span", null, "Values"),
    ),
    group.folders.map((one) => {
      const [props, about] = place(one, known, metric);
      const isKnown = one.mean !== null;
      return h(
        "a",
        props,
        about,
        h(
          "span",
          { class: "values", "aria-hidden": "true" },
          middle(),
          isKnown && !rate && at(h("i", { class: "spread" }), { left: `${along(one.min)}%`, width: `${along(one.max) - along(one.min)}%` }),
          isKnown && at(h("i", { class: `mean ${one.differs ? "differs" : ""}` }), { left: `${along(one.mean)}%` }),
        ),
        h("span", { class: "num" }, text(one.mean)),
        h("span", { class: "num" }, distance(one.mean, group.middle)),
        h("span", { class: "num muted" }, count(one.count)),
      );
    }),
  );
}

/** Categories have no middle. They are compared by their shares. */
function tallies(group, known, metric) {
  const all = {};
  for (const { tally } of group.folders) for (const [name, n] of Object.entries(tally)) all[name] = (all[name] ?? 0) + n;
  if (!Object.keys(all).length) return h("section", null, title(group), h("p", { class: "muted" }, `${count(group.folders.reduce((sum, one) => sum + one.count, 0))} values that are no numbers`));
  const names = ranked(all, MOST_NAMES).map(([name]) => name).filter((name) => name in all);
  const cells = (...content) => content;
  const section = h(
    "section",
    { class: "of-names", "aria-label": words(group.processor_name) },
    h("div", { class: "compared compared-names muted" }, h("span", null, "Place"), names.map((name) => h("span", null, words(name))), h("span", null, "Values")),
    group.folders.map((one) => {
      const [props, about] = place(one, known, metric);
      return h("a", props, cells(about, names.map((name) => h("span", { class: "num" }, percent(total(one.tally) ? (one.tally[name] ?? 0) / total(one.tally) : null))), h("span", { class: "num muted" }, count(one.count))));
    }),
  );
  section.style.setProperty("--names", names.length);
  return section;
}
