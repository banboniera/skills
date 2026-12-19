---
description:
  Prevent concrete production failures without changing intended behavior.
argument-hint: "<path>"
---

# Improve

## Check the target

Arguments: {{ args | tojson }}

Accept exactly one file or directory in a Git repository. Quote paths with
spaces.

- For missing, multiple or ambiguous targets, ask and stop.
- Outside a Git repository, explain and stop.

Work silently. Honor read-only requests.

## Identify what could go wrong

Review every maintained target file, including tests, build inputs and platform
variants. For each serious risk, trace the trigger, exposed user or resource,
existing protection and consequence. Consider:

- Interrupted writes, concurrent updates, duplicate work and lost data.
- Trust boundaries, tenant isolation and sensitive data exposure.
- Dependency failures, timeouts, resource exhaustion and hot-path costs.
- Deployment order, migrations, stored state and older clients.
- Blocked user journeys, including accessibility and failure recovery.
- Missing regression coverage where a consequential failure could escape.

Check real consumers, configuration and tests. Verify dependency assumptions at
the pinned version against official docs or source. Show a realistic load or
failure condition, not just a pattern that looks risky.

If actual callers already get wrong results, report that defect separately for
`/verify` rather than silently changing the contract.

## Prevent and demonstrate

Make changes only to address risks serious enough to block release or cause a
concrete incident. Skip style changes, speculative abstractions and unreachable
cases. Prefer removing the failure mode over adding defensive layers. Compare
protection, complexity and operating cost against leaving the risk alone. If
nothing qualifies, report what you reviewed and stop.

Before editing, preserve baseline evidence and plan how to prove the
improvement. Group changes requiring approval in `ask`. In the request, identify
affected consumers and data, explain the consequences and offer the option to
make no change. If the impact changes, recheck approval before proceeding.

Apply only authorized changes. Fix the same verified risk wherever it occurs
within scope.

Use a failing scenario, bounded measurement or user-level check to show the
improvement. For a test coverage gap alone, add a meaningful test that passes
against the unchanged behavior. Verify both the stressed case and normal use.
Remove scratch work and run required checks on the final state.

## Report

For each prevented failure, give its location and proof. Report any breaks,
skipped risks, unverified areas and existing defects. Don't claim a gain you
didn't observe.
