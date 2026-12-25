---
description: Verify one review’s findings and fix confirmed issues.
argument-hint: "[latest | <source>]"
---

# Review resolve

Source: {{ args | tojson }}

Accept one report title, reference or file (`@path` or `path`). With no argument
or `latest`, use this conversation’s latest review or council report with
findings. Review requests, progress updates and advisor notes the user hasn't
adopted don't qualify. For a council, use the consolidated report if there is
one.

If no report qualifies, or the source is unreadable, ambiguous, incomplete or
has no findings, say so and stop. Don't substitute another source or start a
review.

## Assess every finding before editing

Get any required approval before running a probe or check, not just before
fixing. Isolate probes and keep delegated investigation read-only.

Include amendments and unnumbered findings. Judge each claim separately from its
suggested fix. If repairs for this review have already started, judge against
the code before those repairs, then verify the repairs.

- **True:** for a bug, show a reachable case, its cause and evidence of the
  expected behavior that doesn't come from the code under review. Otherwise,
  prove the stated fact.
- **False:** show what rules it out. Passing stress tests can't rule out a race.
- **Already fixed:** identify the fix and prove it works.
- **Undetermined:** name the missing evidence or decision. Don't fix it.

## Settle decisions

Breaking an existing contract needs approval even when the fix restores intended
behavior. Before editing, group open decisions in one `ask` call with evidence,
options, consequences and a **Leave unresolved** choice. Hold declined,
unresolved or unanswered fixes and anything that depends on them. Continue with
the rest. If a new decision comes up during repairs, ask before making the edits
it affects.

## Fix and verify

Unless a fix is held, fix each confirmed root cause everywhere it occurs. After
the last edit, run the required checks and test affected callers.

- **Bugs:** the failing case now passes.
- **Test gaps:** the new test fails on an isolated, deliberately broken copy and
  passes on correct code.
- **Refactors:** behavior is unchanged.

If a fix still causes a regression after two correction attempts, withdraw only
that fix, rerun affected checks and explain why.

## Report

Name the source and count findings by outcome. Give one row per finding in
original order: **ID / priority | Finding | Verdict and action | Proof or
blocker**. If a finding makes several claims, show each outcome in its row. Mark
confirmed but unfixed findings **true, held**. Then list check results, reasons
for skipped checks and unrelated issues.
