---
description: "Check the decision and verification plan before editing agent guidance"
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

# Before changing agent guidance

Use [skill-author](skill://skill-author).

- Before editing, define the scope, what must stay intact and how to check it.
- If the edit already ran, compare with the original and fix only the gaps.
