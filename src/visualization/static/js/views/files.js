/** Which files came, and how did each one end? A list, and the file that is open stands beside it. */

import { failure, get } from "../api.js";
import { h } from "../dom.js";
import { fileLink, nameOf, preview, state } from "../file.js";
import { clock, duration, words } from "../format.js";
import { breakable, choice, empty, heading, loading, notice, select, when } from "../parts.js";
import { address } from "../router.js";

const PAGE = 50;
const MAX = 200;
const WHICH = [["", "All"], ["failed", "Failed"]];

export const title = () => "Files";

export const load = ({ processor, station, state: which, since, until, limit = PAGE }) => ({
  files: get("files", { processor, folder: station, state: which, since, until, limit }),
  names: get("pipeline/names"),
});

/** With room for both, the newest file is open right away. The address says which, so that it stays. */
export const first = ({ files }) => (matchMedia("(min-width: 64rem)").matches ? files?.data?.files[0]?.task_id : undefined);

export function render({ files, names }, params) {
  const { processor = "", station, state: which = "", since, until } = params;
  const to = (changes) => address("files", { ...params, file: null, limit: null, ...changes });
  const options = (names?.data?.names ?? []).map((name) => [name, words(name)]);
  return [
    heading("Files", [
      since && h("a", { class: "chip", href: to({ since: null, until: null }), "aria-label": `${clock(since)} to ${clock(until)}, remove` }, `${clock(since)} to ${clock(until)}`, h("span", { "aria-hidden": "true" }, "×")),
      station && h("a", { class: "chip", href: to({ station: null }), "aria-label": `${words(station)}, remove` }, words(station), h("span", { "aria-hidden": "true" }, "×")),
      select("processor", "Processor", [["", "All processors"], ...options], processor, (value) => {
        location.hash = to({ processor: value, station: null });
      }),
      choice("Which files", WHICH, which, (value) => to({ state: value })),
    ]),
    files ? list(files, params) : loading(),
  ];
}

function list(answer, params) {
  if (!answer.ok) return notice(failure(answer, "The files are"));
  const { files, complete } = answer.data;
  const limit = Number(params.limit ?? PAGE);
  if (!files.length) return empty(complete ? "No files." : "No files in the part of the history that is listed here.");
  return [
    h("ul", { class: "files" }, files.map((file) => h("li", null, row(file, params)))),
    files.length >= limit && limit < MAX
      ? h("p", { class: "more" }, h("a", { class: "button", href: address("files", { ...params, limit: Math.min(MAX, limit * 2) }) }, "Show more"))
      : !complete && h("p", { class: "more muted" }, "Older files are not listed."),
  ];
}

const row = (file, params) =>
  fileLink(
    file,
    address("files", { ...params, file: file.task_id }),
    file.task_id === params.file,
    preview(file),
    h("span", { class: "what" }, h("span", { class: "key" }, breakable(nameOf(file))), h("span", { class: file.error ? "danger" : "muted" }, file.error ?? words(file.processor_name ?? ""))),
    file.duration_ms || file.error ? null : state(file),
    h("span", { class: "muted took" }, file.duration_ms && duration(file.duration_ms)),
    h("span", { class: "muted ended" }, when(file.at)),
  );
