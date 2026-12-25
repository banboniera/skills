---
description: Find and fix reachable defects in a file or directory.
argument-hint: "<path>"
---

# Verify

Target: {{ args | tojson }}

Require one unambiguous file or directory. Otherwise ask and stop. Outside a Git
repository, explain and stop. Work silently in the current tree. For read-only
requests, investigate and report without changing anything.

Group approval requests in `ask`. Obtain required approvals before running the
check or applying the fix. Defer unanswered items and continue safe work.

- Before reproducing a failure that could affect data, consumers or another
  system, describe the check, target and possible effects.
- For fixes needing approval, including product decisions and breaking changes,
  show the trigger, actual and proposed results, affected consumers and the
  option to leave behavior unchanged.

Inspect every maintained file in the target. Trace real inputs to observable
results and side effects. Check test coverage for errors, state transitions,
authorization, concurrency, persistence and recovery. Skip redesigns and general
hardening.

Establish expected behavior from contracts, callers and pinned dependency docs.
Inspect source if they conflict. Reuse evidence for the same input and baseline.
If the failure or cause remains unclear, reproduce safely with a regression test
through the public interface or, if impractical, a minimal probe. In read-only
mode, use only checks that change nothing. If none can establish the failure,
report the missing evidence.

- **Proven:** Evidence establishes the expected result, shows how a real caller
  can trigger a different result and explains why. In read-only mode, report the
  defect without fixing it. Otherwise, fix the root cause across all occurrences
  and affected callers in scope. Keep regression tests, converting probes where
  practical.
- **Suspected:** Report missing evidence and how to obtain it. Outside read-only
  mode, fix only with explicit approval.
- **Disproved:** Drop it.

For directories, check for missed files and close or report gaps. After the last
edit, exercise failing scenarios and affected callers and run required checks.
Before reporting, remove only your scratch work, even if no fix was needed.

Report scope, locations, scenarios, results and consumer impact. Separate
verified fixes from approved changes for unreproduced failures.
