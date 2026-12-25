/** Makes the overview fit on one screen: it is looked at from afar, and nobody scrolls there. */

const WIDE = 800; // px, room for the table and the detail next to each other
const LOWEST = 400; // px, below that the page scrolls as any other
const ROW = { least: 46, most: 72 };
const NAMES = 36; // the row with the names of the columns
const HAPPENED = 130; // room that is kept for what happened: its name and two entries

/** How high a row is, and how much of the height the table gets. */
export function shareOut(room, lines, hasHappened) {
  const free = room - (hasHappened ? HAPPENED : 0);
  const row = Math.floor(Math.min(ROW.most, Math.max(ROW.least, (free - NAMES) / lines)));
  return { row, table: Math.min(NAMES + lines * row, free) };
}

const bottomOf = (element) => element.getBoundingClientRect().bottom;

/** Hides the entries at the end that would stick out. Returns how many. */
function hideBeyond(entries, limit) {
  for (const entry of entries) entry.hidden = false;
  const out = [...entries].filter((entry) => bottomOf(entry) > limit + 1);
  for (const entry of out) entry.hidden = true;
  return out.length;
}

/** What is less important goes first: first the air between the stations, then pictures, then reasons, then stations. */
function fitDetail(detail, limit) {
  const parts = [...detail.children];
  const more = detail.querySelector(".more-stations");
  const stations = detail.querySelectorAll("a.station");
  const sticksOut = () => parts.some((part) => !part.hidden && bottomOf(part) > limit + 1);
  detail.classList.remove("is-dense");
  for (const part of [...parts, ...stations]) part.hidden = false;
  if (more) more.hidden = true;
  if (sticksOut()) detail.classList.add("is-dense");
  for (const name of ["pictures", "why"]) {
    const part = detail.querySelector(`[data-part="${name}"]`);
    if (part && sticksOut()) part.hidden = true;
  }
  if (more && sticksOut()) {
    more.hidden = false;
    hideBeyond(stations, limit - more.offsetHeight);
  }
}

function fit(facility) {
  const table = facility.querySelector(".lines");
  const detail = facility.querySelector(".detail");
  const happened = facility.querySelector(".happened");
  const entries = happened?.querySelectorAll("li") ?? [];
  const isWide = facility.clientWidth >= WIDE;
  const room = innerHeight - (facility.getBoundingClientRect().top + scrollY) - parseFloat(getComputedStyle(facility).paddingBottom);
  const isFitted = isWide && room >= LOWEST;
  facility.classList.toggle("is-wide", isWide);
  // With little width the detail opens below its row.
  if (isWide && detail.parentElement !== facility) facility.append(detail);
  else if (!isWide && detail.parentElement !== table) table.querySelector("[aria-current]").after(detail);
  facility.style.height = isFitted ? `${room + parseFloat(getComputedStyle(facility).paddingBottom)}px` : "";
  if (!isFitted) {
    facility.style.removeProperty("--row");
    facility.style.gridTemplateRows = "";
    for (const one of [...entries, ...detail.children, ...detail.querySelectorAll("a.station")]) one.hidden = one.classList.contains("more-stations");
    return;
  }
  const { row, table: height } = shareOut(room, table.querySelectorAll(".line-row").length, entries.length > 0);
  facility.style.setProperty("--row", `${row}px`);
  facility.style.gridTemplateRows = `${height}px minmax(0, 1fr)`;
  const limit = facility.getBoundingClientRect().top + room;
  hideBeyond(entries, limit);
  fitDetail(detail, limit);
}

let isListening = false;

/** Keeps an overview fitted for as long as it is on the page. */
export function keepFitted(facility) {
  if (!isListening) {
    isListening = true;
    addEventListener("resize", () => document.querySelectorAll(".facility").forEach(fit));
  }
  new ResizeObserver(() => facility.isConnected && fit(facility)).observe(facility.querySelector(".lines"));
  return facility;
}
