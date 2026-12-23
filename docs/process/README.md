# How work flows

[AGENTS.md](../../AGENTS.md) wins over this page. Each role reads AGENTS.md and its own brief, nothing more.

| Role | Does | Brief |
|---|---|---|
| Orchestrator | Picks ready tasks, starts workers and reviewers, tracks state, talks to the owner | [orchestrator.md](orchestrator.md) |
| Planner | Turns a wish into tasks with acceptance criteria | [planner.md](planner.md) |
| Worker | Builds one task, test first, and opens the pull request | [worker.md](worker.md) |
| Reviewer | Decides with fresh eyes whether the pull request does what the task says | [reviewer.md](reviewer.md) |
| Ask | Answers questions about the project, changes nothing | [ask.md](ask.md) |

Claude Code finds the last four as subagents in `.claude/agents/`. Other tools get the brief as a prompt.

## The path of a task

```
wish -> planner -> criteria + task -> orchestrator -> worker -> pull request -> reviewer -> owner merges
                                                        ^                          |
                                                        +------- findings ---------+
```

| State | Meaning | Who moves it on |
|---|---|---|
| Backlog | Written down, not agreed | Owner |
| Todo | Ready to build | Orchestrator |
| In Progress | One worker, one branch | Worker |
| In Review | Pull request open, checks green | Reviewer, then owner |
| Needs Input | Waits for a decision; the question carries a default | Owner |
| Done | Merged | Owner |

Tasks live in the project's own Plane project, so they never mix with other work. A task is named by a stable key
such as `event-time-windows`. Open criteria in `docs/requirements.md` point to that key.

## Ready and done

**Ready:** the task names its criteria, its scope and what is out of scope, its risk, and the tasks it depends on.

**Done:** every criterion has a test that failed before the change; `pixi run check` is green; the docs and the
changelog describe the new behaviour; a reviewer passed it; the owner merged it.

## Risk decides the review

| Risk | Examples | On top of green checks |
|---|---|---|
| Low | Docs, wording, test-only | One reviewer |
| Medium | Interface, refactoring, new processor | Reviewer runs it; screenshots for the interface |
| High | Offsets, delivery, storage layout, hash chain, statistics | Reviewer reverts the fix to see the tests fail, tries failure paths, and checks numbers by hand |

## Trace

`docs/requirements.md` holds requirements (`REQ-AREA-n`) and their acceptance criteria (`AC-AREA-n.m`). Tests cite
criteria. `pixi run trace` fails when a criterion has neither a test nor an open task, when a test cites a criterion
that does not exist, or when an open criterion already has a test. `pixi run trace --matrix` prints the whole table.

From a line of code: `git blame`, pull request, task, criterion, decision. From a criterion: the tests in the matrix.
