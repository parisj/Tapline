/** The facility at a glance: what needs somebody, how every station does, and whether the machine keeps up. */

import { failure, get } from "../api.js";
import { attention, problems } from "../attention.js";
import { board, flow } from "../board.js";
import { h } from "../dom.js";
import { count, plural } from "../format.js";
import { MISSING, empty, heading, link, loading, notice } from "../parts.js";

export const title = () => "Overview";

/** Always the last hour: this page is about now. What happened before is on the pages of the stations. */
export const load = () => ({ facility: get("stations", { range: "1h" }), status: get("status") });

export function render({ facility, status }, params) {
  if (!facility) return [heading("Overview"), loading()];
  const services = status?.data?.services ?? [];
  if (!facility.ok) return [heading("Overview"), notice(failure(facility, "The stations are"))];
  const { data } = facility;
  const { stations } = data;
  const reason = data.available ? null : services.some(({ name, state }) => name === "Prometheus" && state === "up") ? "no_pipeline_data" : "prometheus_unreachable";
  const isNew = stations.length > 0 && (reason === "no_pipeline_data" || stations.every(({ files }) => files === 0));
  const wrong = problems(data, services);
  return [
    heading(headline(data, wrong)),
    reason && status && notice(MISSING[reason]),
    attention(wrong, stations, params),
    stations.length > 0 ? board(stations, params) : empty(["No folder is watched yet. ", link("pipeline", { add: "folder" }, h("span", { class: "link" }, "Add a folder"))]),
    data.available && stations.length > 0 && flow(data),
    isNew && empty("No results yet. Put a file into one of the watched folders."),
  ];
}

/** Says first what matters. That everything runs is only said when everything is known. */
export function headline({ available, stations }, wrong) {
  const affected = new Set(wrong.flatMap((one) => one.stations)).size;
  if (affected) return h("span", { class: "danger" }, `${count(affected)} of ${plural(stations.length, "station")} ${affected === 1 ? "needs" : "need"} attention`);
  if (wrong.length) return h("span", { class: "danger" }, plural(wrong.length, "problem"));
  if (!available || !stations.length || stations.some(({ files }) => files === null)) return "Overview";
  return stations.length === 1 ? "The station is running" : `All ${count(stations.length)} stations are running`;
}
