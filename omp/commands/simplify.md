---
description: Simplify code without changing its behavior.
argument-hint: "[<path>...]"
---

# Simplify

Reduce what maintainers must learn, trace or keep in sync to predict behavior
and change code safely. Make necessary complexity explicit. Don't optimize
for line count or diff size.

Paths: {{ args | tojson }}

Start with the listed files and directories recursively. Strip one leading
`@` per path. Stop if any path is missing. Without arguments, start with
uncommitted changes, including untracked files.
Never edit generated files or applied migrations. Stop if nothing qualifies.

Use the working tree as the baseline. Preserve unrelated work. Don't stage,
unstage or commit. Work silently.

Use `ask` before changing behavior or taking any action requiring approval.
Batch independent decisions in one form. Describe each change and its impact
beside a prechecked approval checkbox. Apply only the proposals the user
submits as checked. A timeout, cancellation or missing response grants
no approval.

## Understand the problem

Trace callers, tests and docs. Distinguish requirements from implementation
choices. Identify what makes behavior hard to predict or code hard to change.
Refactor related code and tests across the project. Avoid unrelated edits
and reformatting.

Unless explicitly authorized, preserve contracts, accepted inputs, results,
errors, side effects, ordering, synchronization and resource limits.

## Choose a design

Consider eliminating the source of complexity, reusing existing code,
refactoring in place, replacing the implementation or leaving it unchanged.
Choose the clearest solution that meets all requirements. Among equally
clear solutions, prefer fewer concepts, components and dependencies.

- Follow project conventions unless requirements differ or a simpler
  one replaces several.
- When exceptions accumulate, reconsider the rule or data model. Prevent
  invalid states by design where practical. Keep genuine exceptions visible.
- Share rules that must change together. Keep independent policies separate
  even when they look alike. Split unrelated workflows instead of adding flags.
- Group related decisions. Choose names that convey purpose. Extract a
  helper if its contract lets readers skip the details, even with one caller.
  Inline helpers that obscure the logic without hiding meaningful complexity.

Skip cosmetic or speculative changes. Stop when no worthwhile simplifications
remain in the starting points or the causes traced from them.

## Apply the design

Plan checks before editing. Establish a behavioral baseline before rewrites
and for any behavior at risk that existing tests don't cover.

- Check references, configuration and dynamic lookups before declaring
  code unused. Delete superseded code. When authorized to retire an
  interface, migrate all callers without shims or aliases.
- Remove redundant conversions and state. If a value is inexpensive to
  calculate, derive it instead of keeping copies in sync. Preserve
  historical snapshots.
- Keep validation at trust boundaries. Remove a guard only if every path
  already guarantees its condition.

## Verify the result

Compare the same maintenance task before and after the change. Identify
what maintainers can now understand or change with less tracing or
coordination. Remove needless dependencies and indirection you introduced.
Undo your edits if they offer no concrete benefit or merely shift
complexity to callers, configuration or operations.

Run required checks. Test through affected callers, including edge cases
and failures. Never weaken tests. Fix regressions you introduced. If a
change is unsafe or unverifiable, undo only your edits to that change
and rerun affected checks.
