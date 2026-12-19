---
description: Design independently, compare after discussion, then deliver the best solution.
argument-hint: "[<task> | <constraints>]"
---

# Best

Task: {{ args | tojson }}

Pause affected edits and workers from any interrupted workflow.
Preserve user limits, required checks and checkout isolation.

Apply the arguments to the current task. If neither the arguments nor
the conversation identifies a task, ask what to work on and stop.
For an advice-only request, recommend without building.

## Choose the research mode

Use [first principles](skill://first-principles).

- **Independent (default):** if the user requires Council for this phase,
  resolve its independence and approval requirements before dispatch.
  Without inspecting the project, obtain a researched design, present it
  and stop for discussion. Keep the original design distinct from later
  revisions. Inspect the project only when the user asks to compare
  or proceed with implementation.
- **In context (only on explicit request):** skip the blind design phase
  and compare directly.

## Compare when invited

Trace consumers, tests and actual behavior. Check the installed version
against current stable documentation and relevant changes since that
version. Verify decisive claims against independent sources or the
implementation itself. Reconsider both designs against newly discovered
constraints.

For architecture, data models, dependencies or module contracts, use
[Council](skill://council) to assess the decision before committing to it.
Reuse an applicable panel's evidence. Hold dependent work if required
review cannot proceed.

Don't conceal limitations with special cases or suppressed errors.
Get approval for unavoidable workarounds.

Report what changed your choice, if anything, and why.

## Deliver the selected outcome

Prove a contract is internal before relying on `/best` to replace it.
Breaking external contracts, destructive data operations, live changes
and changes to other repositories still require separate approval under
the engineering rules.

For a build, `/best` permits replacing the approach, including dependencies
and repo-internal contracts, without compatibility shims. This supersedes
an inherited behavior-preservation default, not an explicit user limit.

Look for the active [implementation procedure](implement.md) at
`.omp/commands/implement.md` in the project first, then at
`$PI_CODING_AGENT_DIR/commands/implement.md` (`PI_CODING_AGENT_DIR`
defaults to `~/.omp/agent`). If the procedure is unavailable, hold the build.

Read and follow it from **Prepare delivery** onward with the selected
design, scope and approvals. Don't restart discovery. Include the
research and comparison in the delivery report.
