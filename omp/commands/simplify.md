---
description: Simplify code without changing its behavior.
argument-hint: "[<path>...]"
---

# Simplify

Reduce what maintainers must learn, trace or keep in sync to predict behavior
and change code safely. Make necessary complexity explicit. Don't optimize
for line count or diff size.

## Set the scope

Paths: {{ args | tojson }}

- With arguments, strip one leading `@` per path. Stop if any path is missing.
  Start with the listed files and directories, including subdirectories.
- Without arguments, start with uncommitted changes, including untracked files.

Never edit generated files or applied migrations. Stop if nothing qualifies.

Use the working tree as the baseline. Preserve unrelated work. Don't stage,
unstage or commit. Work silently.

## Preserve behavior and get approval

Unless explicitly authorized, preserve contracts, accepted inputs, results,
errors, side effects, ordering, synchronization and resource limits.

Use `ask` before changing behavior or taking any action requiring approval.
Batch independent decisions in one form. Describe each change and its impact
beside a prechecked approval checkbox. Apply only the proposals the user
submits as checked. A timeout, cancellation or missing response grants
no approval.

## Understand the problem

For broad targets, track scope internally by area. Search hits and reviewer
agreement identify candidates, not coverage. Before stopping, account for
each area, including delegated work. Identify what was reviewed and justify
any exclusions. Review the remaining areas or report the gaps instead of
claiming completion.

Trace callers, tests and docs. Distinguish requirements from implementation
choices. Identify what makes behavior hard to predict or code hard to change.

## Choose a design

Consider eliminating the source of complexity, reusing existing code,
refactoring in place, replacing the implementation or leaving it unchanged.
Choose the clearest solution that meets all requirements. For equally
clear solutions, prefer fewer concepts, components and dependencies.

- Follow project conventions unless requirements differ or a simpler
  convention replaces several.
- When exceptions accumulate, reconsider the rule or data model. Prevent
  invalid states by design where practical. Keep genuine exceptions visible.
- Share rules that must change together. Keep independent policies separate
  even when they look alike. Split unrelated workflows instead of adding flags.
- Group related decisions. Choose names that convey purpose.
- Extract a helper if its contract lets readers skip the details, even
  with one caller. Inline helpers that obscure the logic without hiding
  meaningful complexity.

Skip cosmetic or speculative changes.

## Apply the design

Plan checks before editing. Establish a behavioral baseline before every
rewrite. Even without a rewrite, establish a baseline for any behavior
at risk that existing tests don't cover.

Refactor related code and tests across the project. Never weaken tests.
Avoid unrelated edits and reformatting.

- Check references, configuration and dynamic lookups before declaring
  code unused. Delete superseded code.
- When authorized to retire an interface, migrate all callers without
  shims or aliases.
- Preserve historical snapshots. Remove redundant conversions and state.
  Derive values that are cheap to compute instead of keeping copies in sync.
- Keep validation at trust boundaries. Remove a guard only if every path
  already guarantees its condition.

When no worthwhile simplifications remain in the starting points or the
causes traced from them, stop simplifying and verify any changes you made.

## Verify the result

Compare the same maintenance task before and after the change. Identify
what maintainers can now understand or change with less tracing or
coordination. Remove needless dependencies and indirection you introduced.
Undo your edits if they offer no concrete benefit or merely shift
complexity to callers, configuration or operations.

Run required checks. Test through affected callers, including edge cases
and failures. Fix regressions you introduced. If a change is unsafe or
unverifiable, undo only your edits to that change and rerun affected checks.
