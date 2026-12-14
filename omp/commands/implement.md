---
description: Build and verify a requested outcome or a selected design.
argument-hint: "[<request> | <design>]"
---

# Implement

Request: {{ args | tojson }}

Treat the arguments as one request. Without arguments, use the unambiguous
selected design in this conversation. Don't infer a selection from a list
of options. Otherwise ask what to implement and stop. A request only for a
decision, review or maintenance sweep belongs to the corresponding workflow;
do not start a build for it.

Keep settled choices. For an open consequential choice, use
[first principles](skill://first-principles) before deciding. If independent
research is requested, honor its discussion stop before reading the project.

## Prepare delivery

Recover the latest request, constraints, approved actions, checkout and any
work already underway. Check the design against actual callers and tests.
For each outcome, identify a public acceptance check, failure cases and
baseline evidence needed before editing. Include required project checks.
Treat an infeasible decision as a blocker for affected work, not permission
to silently substitute another design.

Settle technical questions from evidence. Batch user-only decisions in
`ask` with consequences and a recommendation. Approval must cover the
actual action and target before any check, wrapper or worker can perform it.
Silence and design selection are not action approvals. Continue independent
work when one decision is blocked.

## Review consequential plans before edits

Use this gate for contract, storage, schema or dependency changes, coordinated
changes across components, or distinct correctness risks. Skip it for a
straightforward local change. State which applies and why.

1. Save a sanitized revision at `local://implement-<slug>-r<N>.md`. Include
   requirements, evidence, affected callers, proposed changes, ordering and
   checks, including failure paths.
2. Request [Council](skill://council) artifact review of that revision.
   Resolve material objections against evidence. Record which work is clear,
   held or already proved. For held work, don't run implementation tests,
   make edits or start implementers. A design discussion alone isn't plan
   review.
3. Reuse valid clearance on continuation. If requirements, risk or approach
   change, pause affected work, revise and review the uncovered changes.
   Limit review starts to three per delivery. Without required clearance,
   report the held scope and plan path; don't bypass the gate.

## Build and prove

Capture the baseline including uncommitted changes. For changed behavior,
observe the intended failure before fixing it, then prove success through
the same interface. Use a user-level observation or measurement when a test
can't express it. Preserve unaffected behavior, migrate every affected
caller and remove superseded paths. Don't weaken assertions to get green.

Verify the final state under the engineering rules, including inherited
checks and any checkout handoff. Report delivered outcomes, evidence,
consequential choices, approvals still needed and anything unverified.
For reviewed plans, include the revision, material deviations and dissent.
