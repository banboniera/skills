---
condition:
  - '[\s\S]'
scope: >-
  tool:edit(**/AGENTS.md), tool:write(**/AGENTS.md),
  tool:edit(**/{.omp,omp}/**/{RULES,WATCHDOG}.md),
  tool:write(**/{.omp,omp}/**/{RULES,WATCHDOG}.md),
  tool:edit(**/{.omp,omp}/**/{rules,commands,agents,extensions}/**/*.{md,mdc}),
  tool:write(**/{.omp,omp}/**/{rules,commands,agents,extensions}/**/*.{md,mdc}),
  tool:edit(**/WATCHDOG.{yml,yaml}), tool:write(**/WATCHDOG.{yml,yaml}),
  tool:edit(**/skills/*/**/*.md), tool:write(**/skills/*/**/*.md)
repeatMode: once
---

# Before editing guidance

Read and follow [skill-author](skill://skill-author) in full, even for
incidental edits. Define scope, what to preserve and how to verify it.

- If the guidance has already been edited, compare it with the version
  before the edits under review. Fix only gaps.
- Add guidance for demonstrated failures.
- Remove guidance only when evidence shows it no longer helps.

After the last edit, check for unintended changes in meaning. Run
applicable project checks. Run the guidance audit on files it supports.
