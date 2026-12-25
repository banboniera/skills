---
description: Build and verify a request or the selected design.
argument-hint: "[<request> | <design>]"
---

# Implement

Request: {{ args | tojson }}

Treat arguments as one request. With none, build the design the user selected in
this conversation. If it's missing or ambiguous, ask and stop.

Keep settled choices. Use [first principles](skill://first-principles) for open
consequential decisions or when the user asks for independent research.

## Prepare delivery

Before editing, choose checks that catch partial fixes: what must succeed, fail
or stay unchanged for callers? Get user approval before changing reviewed
acceptance tests.

If a choice proves infeasible, explain why and pause only dependent work. Don't
substitute another design.

## Review consequential plans

Before editing, state whether the work needs review and why. Skip review only
for straightforward local changes without contract, storage, schema or
dependency changes, cross-component coordination or distinct correctness risks.

If work needs review, don't edit or dispatch implementers for it until it's
cleared.

1. Save a sanitized plan at `local://implement-<slug>-r<N>.md`: requirements,
   evidence, affected callers, ordered changes and checks.
2. Have [Council](skill://council) review that revision. Resolve objections
   against evidence and record what's cleared or held.

If requirements, risks or approach change, pause affected work and review only
what prior clearance doesn't cover. Allow at most three reviews per delivery,
including earlier sessions. If work can't be cleared within that limit, don't
build it: report it with the plan path.

## Prove and report

After the last edit, verify through the caller's interface. Observe or measure
what tests can't show. For reviewed plans, report the revision, material
deviations and dissent.
