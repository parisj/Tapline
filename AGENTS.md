# Rulebook for everyone who builds Tapline

One rulebook for people and coding agents. It wins over any brief or task text that says otherwise.

Tapline watches directories, runs a processor on every new file, and shows the results over time. The chain is
ingest, Kafka, workers, MinIO, aggregation, dashboard ([docs/architecture.md](docs/architecture.md)).

## Read first

| Question | File |
|---|---|
| What must the product do, and what proves it? | [docs/requirements.md](docs/requirements.md) |
| What was decided, and why? | [docs/decisions.md](docs/decisions.md) |
| How does work flow, and what is my role? | [docs/process/README.md](docs/process/README.md) |
| How should the interface look and behave? | [docs/design-system.md](docs/design-system.md) |

## Rules

1. **Never push to `master`.** Every change is a pull request. The owner merges.
2. **Test first.** Write the test, see it fail for the right reason, then write the code. A bug fix starts with a
   test that reproduces the bug.
3. **Trace it.** Behaviour is described by an acceptance criterion in `docs/requirements.md`. The test cites it:
   `@pytest.mark.req("AC-TASK-1.1")` in Python, `[AC-UI-1.1]` in a JavaScript test title.
4. **Never weaken a check to get green.** No deleted assertions, no new ignores, no skips without a reason in the
   pull request.
5. **Never report success you did not observe.** This holds for the code (a failed upload is a failed task, an
   unknown number is shown as unknown) and for your own reports.
6. **One task, one pull request.** What you find on the way goes into the plan, not into the diff.
7. **Nobody reviews their own work.**
8. **This repository is public.** No secrets, personal data, private host names or local paths.

## Who decides

| Builder decides alone | Builder decides and logs it in `docs/decisions.md` | The owner decides first |
|---|---|---|
| Implementation, tests, refactoring inside the task | New development dependency with a permissive licence | Scope, priorities, releases |
| Bug fix with a test | Interface wording and layout inside the design system | New runtime dependency or service |
| Keeping docs true | Splitting or merging tasks | Breaking change to an API, topic or storage layout |
| | | Loosening a check or a criterion, licence, spending |

A question to the owner always carries the default you would take.

## Commands

```bash
pixi run test-unit     # fast, no services needed
pixi run lint          # ruff
pixi run format        # ruff format
pixi run typecheck     # mypy
pixi run trace         # criteria against tests
pixi run check         # everything above, as CI runs it
pixi run demo          # the dashboard with made-up data, no services needed
pixi run -e ui test-js # interface logic
pixi run -e ui test-ui # interface in a browser (once: pixi run -e ui playwright install chromium-headless-shell)
```

## Code

- Python 3.12, fully typed. `src/domain` imports nothing from the other packages.
- Small modules with one reason to change. Pass dependencies in; no new module-level globals.
- Catch the exceptions you can handle. A broad `except` needs a reason and must leave a visible failure.
- Comments explain why, not what. Delete dead code; git keeps it.
- Docs change in the same pull request as the behaviour they describe.
