/** Every processor keeps one colour on every page: the one of its place in the configuration. */

const COLOURS = 8;
let order = [];

export function setStreams(names) {
  order = [...names];
}

/** Class that sets --stream for an element and what it contains. A ninth processor shares a grey with the rest. */
export function streamOf(name) {
  const place = order.indexOf(name);
  return `stream-${place >= 0 && place < COLOURS ? place + 1 : "other"}`;
}
