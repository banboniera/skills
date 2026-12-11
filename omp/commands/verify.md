---
description: >-
  Find, reproduce, and fix file or folder bugs. Ask before unproven, product,
  breaking, cross-repo, or irreversible data fixes. No commit.
argument-hint:
  "<path> [focus: wrong results | errors | races | data loss | timeouts |
  consumers]"
---

# Verify

Find bugs in $1, reproduce them, and fix proven or approved defects. A bug
is wrong behavior for real callers and reachable inputs. No progress updates.

Focus (narrows the work, never relaxes these rules): $@[2]

## Scope and baseline

- The first argument must name one file or folder in a git repo. Later
  arguments are focus. If the target is missing or ambiguous, ask and stop;
  if outside a git repo, explain and stop.
- Check the named file or folder, not the whole repo. Include bugs encountered
  in callers you read and other occurrences of the same bug in this repo.
- Use the current tree, including uncommitted changes, as the baseline.
  Before changing it, identify required and targeted checks and preserve the
  pre-edit state or capture evidence you cannot recover later. Record
  pre-existing check failures you observe; never stash or discard user work.

## Find

Check every maintained target file within the focus for wrong results,
reachable input errors (including malicious inputs at exposed boundaries),
swallowed or wrong errors, invalid state transitions, lost or duplicated
data, cross-user or cross-tenant exposure, races, missing transactions,
missing external timeouts or failure handling, and consumer mismatches.
Include tests that cannot catch the failures they claim to guard. Style,
naming, and hardening unreachable inputs are not bugs.

For each candidate, trace callers and inputs, including tests, config and
string references. For external contracts (exports, routes, response fields,
events, queues, env vars, config keys), also check consumers on unmerged
branches (`git branch -a --no-merged`, then `git grep` each) and in every
other git repo in the same parent folder.

Verify relevant dependency, framework or platform behavior at the pinned
version (defaults, timeouts, retries, isolation, escaping, deprecations).
Use Context7 `query-docs` or official docs via `web_search` and `read`;
read installed source if unclear.

## Reproduce

Before any fix, reproduce through a public-interface regression test. Use a
probe only if a test cannot express the scenario. Before writing or running
the reproduction, check whether it would perform an action that needs
approval. If so, reproduce in isolation. If isolation is unavailable,
record what you cannot prove and do not perform the action. Classify:

- **Proven:** fails for the intended reason; the input is reachable from a real
  caller, consumer or exposed boundary; the expectation follows from a contract,
  docs, consumer behavior or stated code intent.
- **Suspected:** reachability or expected behavior is assumed, the test
  still passes after checking the setup, or the failure isn't reproducible.
  Name each assumption and what would settle it.
- **Dropped:** docs, source or real callers contradict it.

Keep classified expectations fixed; if an expectation was wrong, correct
the test and classify again. If nothing is proven or suspected, remove your
dropped-candidate tests, clean up, and report "No bugs found" with coverage.

## Approval

Skip fixes that need unavailable secrets, access or config; don't invent them.
Decide the rest yourself except where approval is required:

- Suspected bugs or fixes that need a product decision.
- Changes to previously working consumer behavior: removed or renamed fields,
  required inputs, stricter validation, changed status or error codes, new
  response enum values, stored formats or published exports. Compare actual
  before/after behavior, even when restoring the documented contract.
- Changes to another repo.
- Irreversible rewrites or deletions of existing data, including migrations
  and backfills.

After reproduction and before the first fix pass, use one `ask` for all
still-unapproved gated fixes. Give each a radio group with file:line,
failure, caller/input, evidence, and any assumptions and how to settle them.
List reasonable fixes, then "Leave unfixed". Preselect the recommendation
without labeling it; state each option's behavior change, consumer breaks,
affected repos and irreversible data effects as applicable.

Only a submitted selection or approval in chat authorizes the exact gated
fix. Obtain it before the first call that can make the gated change,
including through a check, wrapper or worker. Leave it unfixed if declined,
unanswered, canceled, timed out or there's no way to ask. Continue with the
remaining fixes.

## Fix

- Fix every proven ungated bug and every approved fix, including approved
  cross-repo changes. Fix shared code and update all affected callers and
  tests that assert buggy behavior.
- Run the regression test or probe again to prove the fix. For probe-only
  fixes or tests that never failed, also exercise the fix as a user would
  and retain public-interface regression coverage.
- Reproduce and classify bugs found while fixing. Batch newly gated fixes
  after the first pass in the same form and apply only approved ones.

## Checks and cleanup

Before project checks, remove tests you added for dropped, declined, skipped or
reverted candidates. Keep regression coverage for fixed bugs, including
approved suspected and probe-only fixes; a passing probe test isn't scratch.

Run fast checks (lint, types, format checks, compiler) after each fix or small
group. Remove temporary files from check inputs before final checks. Keep
isolated baseline evidence until check failures and warnings have been
classified. Run slow checks (suites, builds, end-to-end runs) once at the end,
covering every changed file.

If a failure or warning might predate your edits, verify against the pre-edit
baseline without altering user work; report confirmed baseline failures
separately. Change behavior assertions only for intentional changes; rewrite
tests tied to replaced internals against the behavior they protect. Don't
weaken other observable assertions. Allow two correction-and-recheck cycles
per regression or new warning; rerun affected fast checks and any already-run
slow checks. If it persists, revert only the fix that introduced it and
verify the remaining fixes before reporting.

After checks and any baseline comparisons, remove remaining temporary files.
Stop only processes you started. Leave changes unstaged and uncommitted;
do not change git state. Delete files with `rm`, not `git rm`.

## Report

1. List each applied fix: file:line, failing scenario and observed test or probe
   result. Distinguish approved but unreproduced bugs from proven fixes.
2. List applied fixes that break consumers, change other repos, or irreversibly
   change data, with file:line and impact. If none, say "No breaking changes".
3. List skipped or reverted bugs with reasons. Omit bugs the user declined.
