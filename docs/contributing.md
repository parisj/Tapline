# Contributing

[AGENTS.md](../AGENTS.md) is the rulebook for everyone, people and coding agents. This page is the short way in.

1. Set up the environment: [development.md](development.md).
2. Agree on the task. Open an issue for anything larger than a small fix; name the acceptance criteria.
3. Branch from `master`: `feature/`, `fix/`, `docs/`, `refactor/` or `test/` plus a short name.
4. Write the failing test, then the code. Cite the criterion from [requirements.md](requirements.md).
5. Run `pixi run check`.
6. Open the pull request and fill in the template. CI must be green and someone else must review it.

Commit messages use the imperative, at most 72 characters in the first line, and explain why in the body.

## Good first contributions

New processors ([how](development.md#add-a-new-processor)), tests for edge cases, and any criterion marked *open* in
the requirements.

## Not accepted

Breaking changes nobody agreed to, dependencies without a reason, code without tests, and secrets of any kind.

Questions: open an issue with the label `question`. Be respectful.
