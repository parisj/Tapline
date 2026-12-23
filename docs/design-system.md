# Design system

The dashboard answers one question per page and stays quiet until something is wrong. The values are in
[`tokens.css`](../src/visualization/static/css/tokens.css); this page says how to use them. See it with
`pixi run demo`.

## The idea

Tapline is many streams that run through one line. That is the picture behind everything: the logo, the overview, the
charts and the colours. People have this page open all day, so it has to be good to look at and calm enough to stay.

## Principles

1. **A processor is a colour.** The same one on every page, by its place in the configuration. The name is always next
   to it, so colour is never the only sign.
2. **Coral is failure.** No processor gets it, and nothing else uses it.
3. **Never invent a value.** What could not be read is a dash, with one sentence that says why. What does not exist
   is left out: categories have no mean.
4. **Show the thing.** An image before its file name, a stream before its number, a line before its average.
5. **Movement means work.** Only the particles in the river move: tasks on their way, faster where more run. They stop
   for readers who ask for reduced motion.
6. **One question per page**, and every filter, range and open file has its own address.

## Pages

| Page | Question |
|---|---|
| Overview | How is the pipeline doing right now? |
| Tasks | What did a task produce? |
| Metrics | What did the processors measure? |
| Processors | Which processor watches what, and how well does it work? |
| System | Is everything the pipeline depends on working? |

## Logo

Four streams bend into one line and form a T. The colours keep their order: teal, blue, coral, amber. Below 24 px the
form with two streams is used. It stands on the dark bar, on white or on the ground colour, never on a picture. Keep
the width of one stream free around it. Files: [`logo.svg`](../src/visualization/static/logo.svg),
[`favicon.svg`](../src/visualization/static/favicon.svg) (two streams).

## Colour

| Token | Light | Dark | Use |
|---|---|---|---|
| `bar` | `#12263a` | `#0f2031` | The bar at the top, tooltips |
| `ground` | `#edf3f5` | `#0b1824` | Page |
| `surface` | `#ffffff` | `#14283a` | Panels |
| `raised` | `#f1f6f7` | `#1b3347` | Row under the pointer, code |
| `line` | `#d5e0e6` | `#2a4459` | Hairlines, streams at rest |
| `text`, `muted` | `#12263a`, `#51667a` | `#e9f1f5`, `#a5b8c7` | Text, labels |
| `accent` | `#2454c4` | `#8db2ff` | Links, focus |
| `good`, `warning`, `danger` | `#148a6a`, `#8a5a00`, `#c93a16` | `#35c9a5`, `#f0b84a`, `#ff8a66` | States, always with a word |
| `failed` | `#e4572e` | `#f06a40` | Failed tasks in the river and in charts |

| Stream | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|
| Light | `#2f6bea` | `#009a94` | `#eba313` | `#c2409f` | `#7a4fc9` | `#4f8f1a` | `#1a86c2` | `#8f5a1c` |
| Dark | `#5b8def` | `#12a59b` | `#c98d14` | `#d96aa8` | `#8f72e0` | `#74a92a` | `#36a6d4` | `#b0762e` |

The order is part of the design: neighbours stay apart for readers with colour blindness. A ninth processor and all
after it share a grey. Streams colour shapes, never text. Every text reaches a contrast of 4.5:1; tests check the
tokens and every visible text in the browser.

## Type and space

Schibsted Grotesk for everything, JetBrains Mono for ids, paths and file content. Sizes: 13 px labels, 15 px text, 17 px
panel titles, 20 px figures in detail pages, 28 px page title, 48 px figures on the overview (24 and 36 px on a phone).
Titles and figures are bold and set tight.

Space comes in six steps: 4, 8, 16, 24, 40 and 64 px. Content sits on panels with a radius of 14 px. Panels have no
border and no shadow, and are never put inside each other. The content is at most 1216 px wide.

## The river

Each processor is a stream. Its width is its share of all tasks in the period, on one scale; a stream is never thinner
than 5 px, so that a single task stays visible. A processor at rest is a grey line. Failures leave the river as a coral
branch. A stream is a link to its tasks.

## Charts

`charts.js` draws lines, stacked streams, bars, points and heat maps, in the colour of their processor. One axis per
chart. Lines are 2 px, grid lines are hairlines and
the line breaks where nothing was recorded. Stacked streams name every part in the tooltip and the table. Every chart has a tooltip and a *Show as table* view; lines can also be read with
the arrow keys.

## Words

Plain and short, sentence case, no exclamation marks. A message says what happened and what follows from it: "The
storage does not answer, so the tasks are unknown." An empty page says what to do next. Units have a space: 68 ms,
99.2 %.

## Adding to it

Use what is in `parts.js` before you build something new. A new page is a module in `js/views/` with `load`, `render`
and `title`, a line in `router.js` and one in `main.js`. Build elements with `h()`; there is no other way to put
content on the page.
