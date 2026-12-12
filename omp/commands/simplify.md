---
description: Simplify code without changing behavior.
argument-hint: "[targets…] [--focus <words>]"
---

# Simplify

Preserve behavior. Never prompt. Skip and report changes that need approval.

Arguments: {{ args | tojson }}

## 1. Scope

Arguments are paths until `--focus` and focus text afterward.
Strip one leading `@` per path. If any path is empty or missing,
identify it, explain `--focus` and stop without editing.

With no paths, use `git status --porcelain -uall`. Skip deletions and use
current filenames. Always exclude generated files and applied migrations.
If nothing qualifies, say so and stop.

## 2. Value

Read relevant docs, callers and helpers. Reduce branching, duplication
or indirection, not just line count.

## 3. Safety

Preserve contracts, entry points, inputs, results, errors, ordering,
synchronization, side effects and test coverage. Skip uncertain changes.
Plan project checks and runtime tests for affected code and callers.
Capture any needed baseline before editing.

## 4. Execution

Respect the requested focus. Outside the targets, update only callers
that must change. Never edit excluded files.

- Trace all references, including dynamic lookups and configuration,
  before deleting code.
- Keep validation at trust boundaries. Remove checks or error handling
  only if every runtime path makes them unnecessary.
- Merge rules in their owning module only when they must change together
  and all copies are in scope.
- Remove needless layers and state. Add no wrappers, single-use
  abstractions, options, flags or shims.
- Update only comments your edits make inaccurate.

## 5. Verification

Run the checks. Fix only regressions you introduced. Undo unsafe or
unverified changes by editing only your work. Rerun affected checks.
Don't commit.

Report what became simpler per file or that nothing changed. Include
check results and blockers.
