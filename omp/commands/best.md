---
description: Design independently, compare after discussion, then deliver the best solution.
argument-hint: "[<task> | <constraints>]"
---

# Best

Task: {{ args | tojson }}

Apply the arguments to the current task. If neither identifies a task,
ask and stop. Preserve user limits, required checks and checkout isolation.
Pause affected edits and workers from any interrupted workflow. For an
advice-only request, recommend without building.

## Start without the existing solution

Use [first principles](skill://first-principles). Default to independent
mode: before inspecting the project, obtain a researched design, present
it and stop for discussion. Keep this original design distinct from later
revisions. If the user also requires Council for this phase, resolve its
independence and approval requirements before dispatch. If the user
explicitly wants an in-context decision, skip the blind phase and compare
directly.

## Compare when invited

Trace consumers, tests and actual behavior. Check the installed version
against current stable documentation and relevant changes since that
version. Verify decisive claims against independent sources or the
implementation itself. Reconsider both designs against newly discovered
constraints. Report what changed your choice and why.

For architecture, data models, dependencies or module contracts, use
[Council](skill://council) to assess the decision before committing to it.
Reuse an applicable panel's evidence. Hold dependent work if required
review cannot proceed. Don't conceal limitations with special cases or
suppressed errors. Get approval for unavoidable workarounds.

## Deliver the selected outcome

For a build, `/best` permits replacing the approach, including dependencies
and repo-internal contracts, without compatibility shims. This supersedes
an inherited behavior-preservation default, not an explicit user limit.
Prove contracts are internal before relying on this grant. External breaks,
destructive data operations, live changes and other repositories still
require separate approval under the engineering rules.

Resolve the active [implementation procedure](implement.md) in the
project's `.omp/commands/` first, then `commands/` under
`PI_CODING_AGENT_DIR` (default `~/.omp/agent`). If it is unavailable,
hold the build. Otherwise read and follow it from **Prepare delivery**
onward with the selected design, scope and approvals. Don't restart
discovery. Include the research and comparison in the delivery report.
