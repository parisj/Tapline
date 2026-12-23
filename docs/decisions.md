# Decisions

Newest last. A decision is never edited, only superseded by a later one. Format: id, what was decided, why, who.

### D-2026-12-23-01: Everything reaches master through a pull request

Test first, linted, typed and reviewed. Decided by the owner: "always do PR, TDD, lint tests, maintainable, clean
production code that can be scaled".

### D-2026-12-23-02: Tapline has its own Plane project

Tapline tasks are kept apart from all other work. Decided by the owner.

### D-2026-12-23-03: Requirements, criteria and tests are linked by id and checked in CI

A document that nothing checks goes stale. The link lives in the test itself, so moving or deleting a test breaks the
build and not the documentation. Logged by the builder.

### D-2026-12-23-04: Delivery is at least once

An input offset is committed only after everything the input produced has been stored or acknowledged. A crash can
repeat work and must not lose it. Repeats are harmless because task ids and object keys are deterministic; where they
are not yet, a criterion is open. Logged by the builder.

### D-2026-12-23-05: The interface is redesigned from scratch

New logo, new colours, fewer pages, less on each page. The owner asked for "clear clean production, minimalistic,
clear design language, not cluttered, improved usability". [design-system.md](design-system.md) holds the result.

### D-2026-12-23-06: An unknown value is shown as unknown

The first dashboard showed 0 when Prometheus was unreachable and 100 % success for every processor that had run. A
monitoring page that guesses is worse than none. Every value in the interface is measured, or shown as unknown.
Logged by the builder.

### D-2026-12-23-07: The dashboard has no build step and no third-party requests

Plain ES modules and CSS, served by the application. Charts are drawn by a small module of our own in place of Plotly,
which was loaded from a CDN: 3.5 MB for four chart types, and no charts at all without internet access. Logged by the
builder.

### D-2026-12-23-08: The interface is tested in a real browser

New development dependencies, both permissive: Playwright (Apache 2.0) and Node.js (MIT) for its built-in test runner.
They live in the pixi environment `ui`, so the application does not carry them. `pixi run demo` serves the same made-up
data the tests use. Logged by the builder.

### D-2026-12-23-09: The interface looks like an engineering tool

Supersedes the look of D-2026-12-23-05, not its goals. The owner rejected two designs: the first as monotone, the
second, colourful with rounded cards and a decorated river, as unprofessional. The direction is that of tools for
engineers, with Flow Engineering as the owner's reference: a navigation at the side, panes divided by hairlines, one
aligned line per folder and processor, and colour only as a marker. The logo comes from the
two directions the owner chose out of about forty drawings, both abstract: bundles of lines that turn.
