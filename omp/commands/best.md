---
description: Design independently, compare on request and build only when asked.
argument-hint: "[<task> | <constraints>]"
---

# Best

Task: {{ args | tojson }}

Apply the arguments to the current task. If there's no clear task, ask and stop.
Pause affected edits and workers.

Look for the best design, not the smallest change. A build may replace the
implementation, dependencies and internal contracts.

1. **Design.** If the user explicitly asks to work in context, skip to step 2.
   Otherwise follow
   [independent research](skill://first-principles/references/independent.md)
   and don't inspect the project until the user has seen the design and then
   asks to compare or build.
2. **Compare** using [first principles](skill://first-principles) in context.
   Check current stable docs as well as the installed version. Consult
   [Council](skill://council) before choosing architecture, data models,
   dependencies or module contracts. Get user approval before adopting a
   workaround.
3. **Build** only when the user asks. Look for [implement.md](implement.md)
   first in the project's `.omp/commands/`, then in `commands/` under
   `$PI_CODING_AGENT_DIR` (default `~/.omp/agent`). If it's in neither, hold the
   build. Otherwise follow it from **Prepare delivery** onward.
