/** Makes the control center fit on one screen: it is looked at from afar, and nobody scrolls there. */

const WIDE = 800; // px, below that the page scrolls as any other
const LOWEST = 600;
const FEWEST = 3; // rows

/** How many rows there is room for, with a line below them that leads to the others when there are more. */
export function rowsThatFit(room, all, row, more) {
  if (all * row <= room) return all;
  return Math.max(FEWEST, Math.min(all, Math.floor((room - more) / row)));
}

function fit(board) {
  const rows = [...board.querySelectorAll(".signal-row:not(.signal-names)")];
  const more = board.querySelector(".more-signals");
  if (!rows.length || !more) return;
  const isFitted = board.clientWidth >= WIDE && innerHeight >= LOWEST;
  const room = innerHeight - (rows[0].getBoundingClientRect().top + scrollY) - parseFloat(getComputedStyle(board).paddingBottom);
  const shown = isFitted ? rowsThatFit(room, rows.length, rows[0].offsetHeight, 40) : Math.min(rows.length, Number(board.dataset.most));
  rows.forEach((row, i) => (row.hidden = i >= shown));
  more.hidden = shown >= rows.length;
  more.querySelector("a").textContent = `${rows.length - shown} more`;
}

let isListening = false;

/** Keeps the board fitted for as long as it is on the page. */
export function keepFitted(board) {
  if (!isListening) {
    isListening = true;
    addEventListener("resize", () => document.querySelectorAll(".board").forEach(fit));
  }
  new ResizeObserver(() => board.isConnected && fit(board)).observe(board);
  return board;
}
