---
description: Review a file or folder for incident-preventing improvements and implement them. Ask before breaking, cross-repo, or irreversible data changes. No commit.
argument-hint:
  "<path> [focus: data integrity | security | failure handling | compatibility |
  performance | tests | accessibility]"
---

# Improve

Review $1 and implement improvements a senior reviewer would block a PR over
or that prevent an incident or user-visible failure. Give no progress reports.

Focus: $@[2]

## Scope

- `$1` must be a file or folder in a git repo. If missing or ambiguous, ask
  and stop; if outside a git repo, explain and stop.
- Review only the target. For qualifying improvements, fix every verified
  occurrence in this repo. Include and preserve uncommitted user work.
- Use focus to guide depth; screen every maintained target file against each
  category below, including test bodies, fixtures, harnesses, build scripts
  and platform-specific code.

## Review before editing

1. **Data integrity:** loss, duplication, corruption, partial writes, missing
   transactions, unsafe retries, races.
2. **Security and privacy:** access checks, tenant isolation, trust-boundary
   validation, secrets, personal data in logs, analytics or storage.
3. **Failure handling:** dependency, network or input failures; timeouts,
   retries, wrong errors; error, loading and empty states.
4. **Deployed compatibility:** contracts, migrations, stored or cached data,
   and old clients, including installed mobile apps.
5. **Performance and resources:** queries in loops, unbounded collections,
   leaked resources, repeated hot-path work, bundle size, startup. Show cost.
6. **Critical test gaps:** money, auth or data regressions tests would miss.
   Read assertions and fixture preconditions; another guard must not mask
   the scenario.
7. **Accessibility:** core frontend or mobile flows blocked for keyboard or
   screen-reader users.

Before judging a candidate, trace callers, tests, configuration and string
references. For external contracts (exports, routes, response fields, events,
queues, env vars or config keys), also search unmerged branches
(`git branch -a --no-merged`, then `git grep` each) and every sibling git repo
in the same parent folder. Confirm dependency, framework and platform behavior
at the pinned version with context7 `query-docs` or official docs via
`web_search` and `read`; read installed source if unclear. Skip unconfirmed
findings.

Each improvement needs a concrete trigger and the failure it prevents. If the
code is already wrong for actual callers and inputs, report the bug separately
and leave it alone. Skip style, naming, cosmetic restructuring, dead code,
speculative abstractions and unreachable cases. If nothing qualifies, report
“Good as is,” the coverage and any existing bugs with file:line and scenario;
stop without edits.

## Clear approvals

Leave improvements that need unavailable secrets, access or configuration
unmade. Do not invent prerequisites. Before any edits, identify remaining
improvements that:

- Break consumers: previously working inputs fail or read differently, e.g.
  removed or renamed fields, new required inputs, stricter validation, changed
  status or error codes, new response enum values, changed stored formats or
  changed published exports.
- Change another repo.
- Irreversibly rewrite or delete existing data, including by migration or backfill.

If any need approval, make one `ask` call with a radio group per gated
improvement. Give file:line, the scenario and impact, then reasonable options
and **Leave unchanged**. Each option states exactly what changes and which
consumers, repos or data are affected. Preselect your recommendation without
labeling it as such.

Only a submitted selection or explicit chat approval authorizes that exact
approach. Check the gate before the first call that can make the change,
including tests, generators, wrappers and delegated work. A decline, unanswered
group, cancellation, timeout or unavailable form leaves that improvement
unmade. Continue with independent improvements.

## Implement and check

For every ungated or approved improvement, identify required and targeted
checks before editing. Preserve the pre-edit tree, including user work, or
capture any baseline evidence you cannot recover after the edit. Apply these
rules in approved repos too. Use the same bar for discoveries during
implementation: hold newly gated improvements, ask about them as above after
the first pass, then implement only approved approaches.

- **Behavior change:** observe a public-interface regression test fail for the
  intended reason before editing production code, then pass after. Use a
  measurement or user-level run if a test cannot show the scenario.
- **Missing coverage:** add a test that passes on unchanged production code;
  do not break production to make it fail.
- Extend existing tests where appropriate. Where supported, exercise each
  change as a user (service request, browser page or emulator).

Run relevant fast checks (lint, types, format check, compiler) after each
change or small group. Remove temporary files from check inputs before
running slow checks once at the end, covering all changes. Keep isolated
baseline evidence until check failures have been classified.
If a failure might predate your edits, verify against the pre-edit tree in
isolation. Change assertions only for intentional behavior changes. When
a test depends on an internal detail you replaced, test the behavior it
protected instead. Fix regressions or, if you cannot, withdraw only the
improvement that caused them.
After a correction or withdrawal, rerun affected fast checks and any
already-run slow checks that cover it before reporting. Report pre-existing
failures and warnings separately.

After checks and any baseline comparisons, remove remaining temporary files.
Stop only processes you started. Leave changes unstaged and uncommitted; use
`rm`, not `git rm`. Never stash or discard user work to obtain baseline evidence.

## Report

1. **Implemented:** file:line, prevented scenario and proving test or
   measurement. Give actual check results and any blockers.
2. **Breaking, cross-repo, or data changes:** file:line and effects. If none,
   say "No breaking changes".
3. **Skipped or reverted:** improvement and reason. Omit user-declined items.
4. **Out-of-scope bugs:** file:line and failing scenario for a separate `verify`.
