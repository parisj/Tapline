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
