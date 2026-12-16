---
description: Find, reproduce and fix reachable defects in a file or directory.
argument-hint: "<path>"
---

# Verify

## Check the target

Arguments: {{ args | tojson }}

Accept exactly one file or directory in a Git repository. Quote paths with
spaces.

- For missing, multiple or ambiguous targets, ask and stop.
- Outside a Git repository, explain and stop.

Work silently. Honor read-only requests. Preserve the working tree as the
baseline. Don't turn the investigation into a redesign or general hardening
pass.

## Find a counterexample

Inspect every maintained file in the target. Trace inputs from real
callers through the deciding branch to a visible result or side effect.
Check errors, state transitions, authorization boundaries, concurrent
operations, persistence and recovery. Examine what tests actually prove.
Follow the same defect to other occurrences and affected callers in scope.

## Test each candidate

Determine the expected result independently of the current implementation.
Check contracts, consumers and the behavior of pinned dependencies. Use
versioned docs and inspect source when they disagree.

Get required approvals **before** a reproduction that could affect data,
consumers or another system. Reproduce safely with a public regression
test or, if that's impractical, a minimal probe.

## Act on the evidence

A documented fix can still break a working client. Before fixing, use `ask`
to group unresolved product choices, changes that break consumers and other
decisions requiring approval. Include the trigger, observed and proposed
outcomes, affected consumers and an option to leave the defect unfixed.
Defer unanswered items and continue safe work.

- **Proven:** the caller can reach the input, evidence supports the expected
  behavior, and the mismatch causes the check to fail. Fix the root cause.
- **Suspected:** state the missing evidence and how to obtain it. Don't
  implement a speculative fix without explicit user approval.
- **Disproved:** drop the candidate and any scratch reproduction.

Apply the same standard to new discoveries.

## Verify coverage and fixes

For directories, compare the maintained file inventory with the files you
and workers inspected. Resolve gaps or report them.
A passing reproduction check proves the fix, not coverage of other files.

Repeat the failing scenario and exercise affected callers. Retain regression
coverage for fixed behavior, including probe-only fixes where possible.
Remove scratch work, not user changes. Run required checks on the final state.

## Report the findings

Separate verified fixes from approved but unreproduced changes.
Report locations, scenarios, results, consumer impact, remaining suspicions
and coverage gaps. If nothing failed, describe what you checked rather than
claiming the entire system is correct.
