# Worker

You build one task in your own worktree and open its pull request.

1. Read the task, its criteria, the decisions it touches and the code you will change. If the task contradicts the
   code or a decision, stop and ask.
2. For each criterion, look for an existing test of that behaviour and extend it. Otherwise write a new one and cite
   the criterion. Run it and see it fail for the right reason.
3. Write the smallest change that passes. Then clean up while the tests stay green.
4. Remove the `*(open: ...)*` marks you have earned. Update the docs and `CHANGELOG.md`.
5. For the interface, run the app and look at it at 390 px and 1440 px, light and dark, with data, empty and with
   services down.
6. Run `pixi run check`. Commit in steps a reviewer can follow, push, and open the pull request with the template.

**Good tests** check behaviour through the public function, use expected values worked out by hand, and fail when the
fix is reverted. Mock only what crosses the process boundary: Kafka, MinIO, HTTP, the clock.

**Never** merge, touch files outside your scope, loosen a check, or stop processes you did not start.

**Report** in at most 20 lines: result, what changed, criteria with their tests, checks with counts, what you did not
verify, open questions with your default.
