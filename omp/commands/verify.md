---
description: Find, reproduce and fix reachable defects in a file or directory.
argument-hint: "<path>"
---

# Verify

Arguments: {{ args | tojson }}

Accept exactly one file or directory in a Git repository. Quote paths with
spaces. For missing, multiple or ambiguous targets, ask and stop. Outside
a repository, explain and stop. Work silently. Honor read-only requests.

## Find a counterexample

Inspect every maintained file in the target. Trace inputs from real
callers through the deciding branch to a visible result or side effect.
Check errors, state transitions, authorization boundaries, concurrent
operations, persistence and recovery. Examine what tests actually prove.
Follow the same defect to other occurrences and affected callers in scope.
Don't turn the investigation into a redesign or general hardening pass.

For each candidate, identify the expected result independently of what the
code does. Check contracts, consumers and pinned dependency behavior. Use
versioned docs and inspect source when they disagree. Preserve the working
tree as the baseline. Reproduce safely with a public regression test or,
if that's impractical, a minimal probe. Get required approvals **before**
a reproduction that could affect data, consumers or another system.

## Act on the evidence

Before fixing, group unresolved product choices, consumer breaks and other
approval boundaries in `ask`. Include the trigger, observed and proposed
outcomes, impacted consumers and a leave-unfixed option. A documented fix
can still break a working client. Hold unanswered items; continue safe work.

- **Proven:** the caller can reach the input, the expected behavior is
  supported, and the check fails for that reason. Fix the root cause.
- **Suspected:** state the missing evidence and how to obtain it. Don't
  implement a speculative fix without explicit user approval.
- **Disproved:** drop the candidate and any scratch reproduction.

Apply the same standard to new discoveries.

## Prove the result

Repeat the failing scenario and exercise affected callers. Retain regression
coverage for fixed behavior, including probe-only fixes where possible.
Remove scratch work, not user changes. Run required checks on the final
state. Separate verified fixes from approved but unreproduced changes.
Report locations, scenarios, results, consumer impact, remaining suspicions
and coverage gaps. If nothing failed, describe what you checked rather than
claiming the entire system is correct.
