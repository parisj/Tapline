/** One thing said completely: what it is, how much, compared with what, since when, and the course that shows it. */

import { h } from "./dom.js";
import { drawCourse, drawFailures } from "./course.js";
import { linesOf } from "./evidence.js";
import { clock, count } from "./format.js";
import { plot, readAt, readWithPointer } from "./plot.js";
import { bare, compared, hrefOfCause, namesOf, said, unitOf, whereOf } from "./signals.js";

/** The large number. The unit beside it is smaller. */
export const figure = (number, unit) => [number, unit && h("small", null, unit)];

/**
 * title, where: what it is about. number, unit, statement: how much. facts: [[name, text], ...]. chart: { draw, look }
 * read(moment): the number at a moment in the chart: { number, unit, statement }. Nothing floats over the chart.
 */
export function subject({ title, href, where, number, unit, statement, brief, facts = [], charts, look = "", isIrregular, isPage, before }) {
  const value = h("div", { class: "subject-number" }, figure(number, unit));
  const words = h("div", { class: "subject-statement" }, statement, brief && h("span", { class: "brief" }, brief));
  if (brief) words.replaceChildren(h("span", { class: "whole" }, statement), h("span", { class: "brief" }, brief));
  const usual = [[...value.childNodes], [...words.childNodes]];
  const article = h("article", { class: `subject ${look} ${isIrregular ? "is-irregular" : ""}` });
  const show = (read) => (moment) => {
    article.classList.toggle("is-read", Boolean(moment));
    if (!moment) {
      value.replaceChildren(...usual[0]);
      words.replaceChildren(...usual[1]);
      return;
    }
    const now = read(moment);
    value.replaceChildren(...figure(now.number, now.unit).filter(Boolean));
    words.replaceChildren(now.statement);
  };
  const plots = charts.map(({ draw, look: size }) => plot(draw, { look: size }));
  readWithPointer(article, plots, charts.map(({ read }) => show(read)));
  article.append(
    h(isPage ? "h1" : "h2", isPage && { tabindex: "-1" }, href ? h("a", { href, "data-item": true }, title) : title, where && [" ", h("span", { class: "quiet" }, where)]),
    h("div", { class: "subject-read" }, value, words, facts.length > 0 && h("dl", { class: "subject-facts" }, facts.map(([name, text]) => h("div", null, h("dt", null, name), h("dd", null, text))))),
    ...[before].filter(Boolean),
    ...plots,
  );
  // The keyboard reads the first chart, one step at a time.
  article.addEventListener("keydown", (event) => {
    const by = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    const [host] = plots;
    if (!by || !host?.reading) return;
    event.preventDefault();
    const step = Math.max(0, Math.min(host.reading.last, (host.step ?? host.reading.last + 1) + by * (event.shiftKey ? 10 : 1)));
    readAt(host, step, show(charts[0].read));
  });
  article.plots = plots;
  article.addEventListener("focusout", () => plots[0]?.reading && readAt(plots[0], null, show(charts[0].read)));
  return article;
}

const valueAt = (signal) => (moment) => ({ number: bare(moment.value, signal), unit: unitOf(signal), statement: clock(moment.time) });
const failedAt = (moment) => ({ number: count(moment.failed), unit: "", statement: `failed, ${clock(moment.from)} to ${clock(moment.time)}` });

/** The chart of a value, for a cause or for a signal that is as usual. */
export const courseChart = (options) => ({ draw: drawCourse(options), read: valueAt(options.signal) });

export const failuresChart = (cause, options) => ({ draw: drawFailures({ failures: cause.failures, begin: cause.since, ...options }), read: failedAt });

/** A cause on the control center. preview: what is known of the file that failed, or undefined while loading. */
export function causeSubject(cause, { signals, folders, times }, { look, preview }) {
  const { number, unit, statement, brief } = said(cause, times.at(-1));
  const signal = { values: cause.values, usual: cause.usual, kind: cause.kind_of_value, unit: cause.unit };
  const isFailing = cause.kind === "failing" && cause.failures;
  const options = { signal, times, cause: cause.kind === "unreachable" ? "silent" : cause.kind, begin: cause.since, others: cause.others, isLarge: look.includes("hero") };
  return subject({
    title: namesOf(cause, signals, folders),
    where: whereOf(cause, folders),
    href: hrefOfCause(cause),
    number,
    unit,
    statement,
    brief,
    facts: compared(cause),
    isIrregular: true,
    look: `${look} is-${cause.kind}`,
    before: isFailing && linesOf(cause, preview),
    charts: [isFailing ? failuresChart(cause) : courseChart(options)],
  });
}
