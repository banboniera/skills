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

Inspect every maintained file in the target.

- Trace inputs from real callers through the deciding branch to a visible result
  or side effect.
- Check errors, state transitions, authorization boundaries, concurrent
  operations, persistence and recovery.
- Examine what tests actually prove.
- Follow the same defect to other occurrences and affected callers in scope.

## Test each candidate

Determine the expected result independently of the current implementation. Check
contracts, consumers and the behavior of pinned dependencies. Use documentation
for the pinned versions. If the evidence conflicts, inspect the source.

- Reuse failure evidence for the same input and baseline.
- Get required approvals **before** any reproduction that could affect data,
  consumers or another system.
- If the failure or its cause remains unclear, reproduce the failure safely with
  a regression test through the public interface or, if that's impractical, a
  minimal probe.

## Act on the evidence

A documented fix can still break a working client. Before fixing, use `ask` to
group unresolved product choices, changes that break consumers and other
decisions requiring approval. Include the trigger, observed and proposed
outcomes, affected consumers and an option to leave the defect unfixed.

Defer unanswered items and continue safe work.

### Classify each finding

- **Proven:** the failing input is reachable from a real caller. Evidence
  supports the expected behavior and explains why the actual result differs.
  Unless the request is read-only, fix the root cause after obtaining any
  required approvals.
- **Suspected:** state the missing evidence and how to obtain it. Don't
  implement a speculative fix without explicit user approval.
- **Disproved:** drop the candidate and any scratch reproduction.

Apply the same standard to new discoveries.

## Verify coverage and fixes

A passing reproduction check proves the fix, not coverage of other files.

- For a directory, compare the inventory of maintained files with the files you
  and workers inspected. Resolve gaps or report them.
- Retain regression coverage for fixed behavior. Where possible, retain it even
  for defects reproduced only with a probe.
- Remove scratch work, not user changes.
- After the last edit, exercise the failing scenario and affected callers and
  run required checks.

## Report the findings

Separate verified fixes from approved changes for unreproduced failures. Report
locations, scenarios, results, consumer impact, remaining suspicions and
coverage gaps.

If nothing failed, describe what you checked rather than claiming the entire
system is correct.
