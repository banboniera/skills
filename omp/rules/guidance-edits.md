---
description: "Read the writing criteria before editing agent guidance"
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

Before making or retrying an edit, read `skill://writing-guidance` and its
`references/writing.md`. For a context file, rule, skill, command or agent,
also read its `references/omp-delivery.md`. Use those instructions
to settle scope and plan verification before editing. If the edit already
ran, review it against the same criteria. Refer to the pre-edit state where
needed and fix only what fails the criteria.
