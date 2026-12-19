---
description: Build and verify a requested outcome or a selected design.
argument-hint: "[<request> | <design>]"
---

# Implement

Request: {{ args | tojson }}

## Identify what to implement

- **With arguments:** treat them as one request.
- **Without arguments:** use the design selected in this conversation. Don't
  infer a selection from a list of options. If the selection is missing or
  ambiguous, ask what to implement and stop.

For a decision, review or maintenance sweep alone, use the corresponding
workflow. Don't start a build.

Keep settled choices. For an open consequential choice, use
[first principles](skill://first-principles) before deciding. If independent
research is requested, present the proposal and stop for discussion before
reading the project.

## Prepare delivery

Recover the latest request, constraints, approved actions, checkout and work in
progress. Check the design against actual callers and tests. Before editing,
define each outcome from the caller's perspective: what should succeed, what
should fail and what must stay unchanged. Choose checks that distinguish those
results from a plausible but incomplete fix. Identify baseline evidence and
required project checks.

### Decisions and approvals

Neither silence nor design selection authorizes an action. Approval must cover
the exact action and target before any check, wrapper or worker can perform it.

Resolve technical questions using evidence. Use `ask` to group decisions only
the user can make. Include consequences and a recommendation.

If a decision is infeasible, block the affected work. Don't silently substitute
another design. If a decision is blocked, continue work that doesn't depend on
it.

## Review consequential plans before edits

Use this gate for contract, storage, schema or dependency changes, coordinated
changes across components, or distinct correctness risks. Skip it for a
straightforward local change. State whether review is required and why.

Start at most three plan reviews per delivery. When resuming, reuse valid
clearance. If requirements, risk or approach change, pause affected work, revise
the plan and review the changes not covered by prior clearance.

1. Save a sanitized revision at `local://implement-<slug>-r<N>.md`. Include
   requirements, evidence, affected callers, proposed changes, ordering and
   checks, including failure paths.
2. Request [Council](skill://council) artifact review of that revision. A design
   discussion alone isn't plan review.
3. Resolve material objections against evidence. Record which work is cleared,
   held or already proved.

For held work, don't run implementation tests, make edits or start implementers.
Without required clearance, report the held scope and plan path; don't bypass
the gate.

## Build and prove

Preserve baseline evidence including uncommitted changes. For changed behavior,
establish the prior result from existing evidence or a safe reproduction when
needed.

Don't weaken assertions to make checks pass. Treat reviewed acceptance tests as
fixed unless the user approves a change. If one conflicts with the request,
surface the conflict before changing the test.

Preserve unaffected behavior, migrate every affected caller and remove
superseded paths.

After the last edit, prove the intended result through the same interface.
Follow the project's verification instructions when available, including the
relevant user flow and a failure case where applicable. If a test can't express
the intended result, use a user-level observation or measurement. Verify the
final state under the engineering rules, including inherited checks and any
checkout handoff.

## Report

Include delivered outcomes, evidence, consequential choices, approvals still
needed and anything unverified. For reviewed plans, include the revision,
material deviations and dissent.
