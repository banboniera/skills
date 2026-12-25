---
description: Simplify code without changing its behavior.
argument-hint: "[<path>...]"
---

# Simplify

Make behavior easier to predict and code safer to change. Judge by what a
maintainer must understand, trace or keep in sync, not by line count or diff
size.

## Scope

Paths: {{ args | tojson }}

- With paths, strip one leading `@` from each. Stop if any path doesn't exist.
  Start with the named files and directories, including subdirectories.
- With no paths, start with uncommitted changes, including untracked files.

Never edit generated files or applied migrations. Stop if nothing qualifies.
Work silently from the current working tree. Preserve unrelated work. Don't
stage, unstage or commit.

For broad targets, track reviewed areas, including delegated work. Search hits
and reviewer agreement don't establish coverage. Justify exclusions and report
any gaps.

## Preserve behavior and get approval

Preserve contracts, accepted inputs, results, errors, side effects, ordering,
synchronization and resource limits unless explicitly authorized to change them.

Before changing behavior or taking any other action requiring approval, use
`ask`. Batch independent proposals in one form. Describe each proposal and its
impact beside a prechecked box. Apply only the proposals the user submits as
checked. Timeouts and cancellations grant no approval.

## Simplify at the source

Trace callers, tests and docs to separate requirements from implementation
choices. Trace the source of complexity beyond the starting points as needed.

Consider removal, reuse, refactoring, replacement or no change. Prefer the
clearest design, breaking ties in favor of fewer concepts and dependencies.
Follow project conventions unless requirements differ or one simpler convention
replaces several. Skip cosmetic and speculative edits.

Plan checks before editing. Establish a behavioral baseline before every
rewrite, regardless of test coverage, and for any behavior at risk that tests
don't cover.

Update affected code and tests together. Never weaken tests.

- Share rules that change together, not independent policies that look alike.
  Split unrelated workflows instead of adding flags.
- When exceptions pile up, rethink the rule or data model. Make invalid states
  impossible where practical and genuine exceptions visible.
- Group related decisions and name them by purpose. Extract helpers that let
  readers skip details, even for one caller. Inline those that only add
  indirection.
- Derive values that are cheap to compute instead of keeping copies in sync.
  Preserve historical snapshots. Remove redundant conversions.
- Keep validation at trust boundaries. Remove a guard only if every path
  guarantees its condition.
- Check references, configuration and dynamic lookups before declaring code
  unused. Delete superseded code. When authorized to retire an interface,
  migrate all callers without shims or aliases.

When no worthwhile simplifications remain in the starting points or their
underlying causes, verify any changes you made.

## Verify

Compare the same maintenance task before and after. Undo your edits if they
offer no concrete benefit or merely shift complexity to callers, configuration
or operations.

Run required checks and test through affected callers, including edge cases and
failures. Fix regressions you introduced. If a change is unsafe or unverifiable,
undo only your edits to that change and rerun affected checks.
