# Design system

The dashboard answers one question per page and stays quiet until something is wrong. The values are in
[`tokens.css`](../src/visualization/static/css/tokens.css); this page says how to use them. See it with
`pixi run demo`.

## Principles

1. **Colour means something.** Blue can be clicked or is data. Red has failed. Amber is unknown or needs a look.
   Everything that works is black, white and grey. There is no green for "good".
2. **Never invent a value.** What could not be read is a dash, with one sentence that says why. What does not exist
   is left out: categories have no mean.
3. **Type and space do the ordering.** Hairlines separate rows. No cards, shadows, gradients, icons or badges.
4. **One question per page.** If a page needs a second heading level inside a section, it is two pages.
5. **Everything has an address.** A filter, a range or an open file is part of the URL, so it can be shared and
   survives a reload.

## Pages

| Page | Question |
|---|---|
| Overview | How is the pipeline doing right now? |
| Tasks | What did a task produce? |
| Metrics | What did the processors measure? |
| Processors | Which processor watches what, and how well does it work? |
| System | Is everything the pipeline depends on working? |

## Logo

A pipeline seen from the side, a tap, and one drop: together a T. The line is always the text colour and the drop is
always the accent. Keep a free space of one drop around it, and never go below 16 px. Files:
[`logo.svg`](../src/visualization/static/logo.svg), [`favicon.svg`](../src/visualization/static/favicon.svg) (follows
the theme).

## Colour

| Token | Light | Dark | Use |
|---|---|---|---|
| `surface` | `#ffffff` | `#14171a` | Page |
| `raised` | `#f5f6f7` | `#1c2024` | Row under the pointer, code, notice |
| `line` | `#dfe2e6` | `#30363c` | Hairlines |
| `text` | `#15181b` | `#eceef0` | Text, logo line |
| `muted` | `#5b646d` | `#9aa4ae` | Labels, secondary text |
| `accent` | `#1f5fa8` | `#7db3ec` | Links, selection, first data series, logo drop |
| `warning` | `#8a5a00` | `#e0b050` | Unknown state |
| `danger` | `#b3261e` | `#f28b82` | Failed, down |
| `second` | `#b4540a` | `#cf7a2e` | Second data series, never for text |

Every text colour reaches a contrast of at least 4.5:1 on `surface` and `raised`. A test checks this.

## Type and space

Inter for text, JetBrains Mono for ids, paths and file content. Five sizes: 13 px labels, 15 px text, 20 px figures in detail
pages, 24 px page title, 32 px figures. The wordmark is 17 px. Two weights besides regular: 500 and 600. Digits in columns are tabular and right-aligned.

Space comes in six steps: 4, 8, 16, 24, 40 and 64 px. The content is at most 1152 px wide.

## Charts

`charts.js` draws lines, bars, points and heat maps. One axis per chart. Lines are 2 px, grid lines are hairlines and
the line breaks where nothing was recorded. A legend appears from two series on. Every chart has a tooltip and a *Show as table* view; lines can also be read with
the arrow keys.

## Words

Plain and short, sentence case, no exclamation marks. A message says what happened and what follows from it: "The
storage does not answer, so the tasks are unknown." An empty page says what to do next. Units have a space: 68 ms,
99.2 %.

## Adding to it

Use what is in `parts.js` before you build something new. A new page is a module in `js/views/` with `load`, `render`
and `title`, a line in `router.js` and one in `main.js`. Build elements with `h()`; there is no other way to put
content on the page.
