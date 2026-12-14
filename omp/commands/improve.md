---
description: Prevent concrete production failures without changing intended behavior.
argument-hint: "<path>"
---

# Improve

Arguments: {{ args | tojson }}

Accept exactly one file or directory in a Git repository. Quote paths with
spaces. For missing, multiple or ambiguous targets, ask and stop. Outside
a repository, explain and stop. Work silently. Honor read-only requests.

## Identify what could go wrong

Review every maintained target file, including tests, build inputs and
platform variants. For each serious risk, trace the trigger, exposed user
or resource, existing protection and consequence. Consider:

- Interrupted writes, concurrent updates, duplicate work and lost data.
- Trust boundaries, tenant isolation and sensitive data exposure.
- Dependency failures, timeouts, resource exhaustion and hot-path costs.
- Deployment order, migrations, stored state and older clients.
- Blocked user journeys, including accessibility and failure recovery.
- Missing regression coverage where a consequential failure could escape.

Check real consumers, configuration and tests. Verify dependency assumptions
at the pinned version against official docs or source. Show a realistic
load or failure condition, not just a pattern that looks risky. If actual
callers already get wrong results, report that defect separately for
`/verify` rather than silently changing the contract.

## Prevent and demonstrate

Change only risks serious enough to block release or cause a concrete
incident. Skip style, speculative abstractions and unreachable cases.
Prefer removing the failure mode over adding defensive layers. Compare
protection, complexity and operating cost against leaving the risk alone.
If nothing qualifies, report coverage and stop.

Before edits, plan proof and preserve baseline evidence. Group gated
changes in `ask` with affected consumers, data, consequences and a choice
to leave unchanged. Apply only authorized changes. Fix the same verified risk
wherever it occurs within scope. Recheck approval if the impact changes.

Use a failing scenario, bounded measurement or user-level check to show the
improvement. For coverage alone, add a meaningful passing test against the
unchanged behavior. Verify both the stressed case and normal use. Remove
scratch work and run required checks on the final state. Report each
prevented failure with location and proof, any breaks, skipped risks,
unverified areas and existing defects. Don't claim a gain you didn't observe.
