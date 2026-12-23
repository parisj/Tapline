# Design system

Tapline is a tool for engineers. It is open all day next to other work, so it shows much, precisely, and without
decoration. The values are in [`tokens.css`](../src/visualization/static/css/tokens.css); this page says how to use
them. See it with `pixi run demo`.

## Principles

1. **A line reads like a sentence.** From this folder, to this processor, this many files, then and then, with this
   result. What belongs together is on one line, and what is compared is in one column.
2. **Every mark means something.** A bar is a stretch of time, its height is a number of files, red is failures, and all
   bars share one scale that is written above them. No curves without a unit.
3. **Colour is a marker.** A processor has a small square of its own colour, the same on every page, and its lines and
   bars carry it. Nothing is filled with colour to look nice. Red is failure and nothing else.
4. **Never invent a value.** What could not be read is a dash, with one sentence that says why. What does not exist
   is left out: categories have no mean.
5. **Divide with lines.** Panes and hairlines, no cards, no shadows, no gradients. Boxes are for things that are
   objects: a button, a field.
6. **One weight does the work.** Regular type in one family. Medium marks a title or a name, bold does not occur.
7. **Everything has an address.** A filter, a range or an open file is part of the URL.

## Pages

| Page | Question |
|---|---|
| Overview | How is the pipeline doing right now? |
| Tasks | What did a task produce? |
| Metrics | What did the processors measure? |
| Processors | Which processor watches what, and how well does it work? |
| System | Is everything the pipeline depends on working? |

The navigation is at the side, with the processors below the pages. The bar at the top names the page and holds what
applies to all of it. Tasks are a list and an inspector side by side. On a phone the navigation moves to the top and
the list and the inspector take turns.

## Logo

Two bundles of lines arrive, turn, and leave in another direction: what comes in leaves changed. It is built from
quarter circles around two opposite corners of a square, three per bundle, and the outer ones meet in the middle. One
colour, that of the text. Below 24 px the form with two lines per bundle is used. Keep a quarter of its width free
around it. Files: [`logo.svg`](../src/visualization/static/logo.svg) and
[`favicon.svg`](../src/visualization/static/favicon.svg), which is the small form and follows the theme.

## Colour

| Token | Light | Dark | Use |
|---|---|---|---|
| `surface` | `#ffffff` | `#171716` | Page, fields |
| `ground` | `#fafaf8` | `#111110` | Navigation, row under the pointer, ground behind pictures |
| `selected` | `#eeeeea` | `#262624` | Selected row or page, as a plain fill |
| `line`, `edge` | `#e4e4df`, `#cbcbc4` | `#2b2b29`, `#454541` | Hairlines; outlines of fields, baselines, the elbow from folder to processor |
| `text`, `muted` | `#161616`, `#666661` | `#ededea`, `#a1a19a` | Text; labels and secondary text |
| `accent` | `#1d3fd1` | `#93aaff` | Keyboard focus |
| `good`, `warning`, `danger` | `#17704a`, `#8f5f00`, `#bf2f1a` | `#4cc38a`, `#e2ad4a`, `#ff8f78` | States, always with a word |
| `failed` | `#d6452b` | `#f0654a` | Failed tasks in charts |

| Processor | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|
| Light | `#2f6bea` | `#009a94` | `#eba313` | `#c2409f` | `#7a4fc9` | `#4f8f1a` | `#1a86c2` | `#8f5a1c` |
| Dark | `#5b8def` | `#12a59b` | `#c98d14` | `#d96aa8` | `#8f72e0` | `#74a92a` | `#36a6d4` | `#b0762e` |

The order follows the configuration and keeps neighbours apart for readers with colour blindness. A ninth processor
and all after it share a grey. The name always stands next to the marker. Every text reaches a contrast of 4.5:1;
tests check the tokens and every visible text in the browser.

## Type and space

Geist for text, Geist Mono for ids, paths and file content. 15 px for everything, 13 px for labels, axes and code, 18 px
for titles, 34 px for figures. On a phone text is 16 px and labels are 14 px. Large figures are set tight.

Space comes in steps of 4, 8, 12, 16, 24 and 40 px. A row is 48 px high, a bar 64 px, a control 36 px, an entry of the
navigation 40 px. Corners are square, except for controls and the selected page with 4 px.

## Charts

`activity.js` draws the bars of the overview, `charts.js` lines, columns, histograms, points and heat maps in the colour of their processor. One axis per
chart, hairlines for the grid, square columns. A line breaks and a column stays empty where nothing was recorded.
Every chart has a tooltip and a *Show as table* view. Charts over time can also be read with the arrow keys.

## Words

Plain and short, sentence case, no exclamation marks. A message says what happened and what follows from it: "The
tasks are unknown: the storage does not answer." An empty page says what to do next. Units have a space: 68 ms,
99.2 %.

## Adding to it

Use what is in `parts.js` before you build something new. A new page is a module in `js/views/` with `load`, `render`
and `title`, a line in `router.js` and one in `main.js`. Build elements with `h()`; there is no other way to put
content on the page.
