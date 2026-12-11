---
description: "Do not mask failing commands in CI, scripts, or containers"
condition:
  - 'continue-on-error:\s*true'
  - '\|\|\s*true\b'
  - '\|\|\s*:\s*$'
  - '\bset\s+\+e\b'
  - '2>\s*/dev/null\s*\|\|'
scope:
  "tool:edit(**/.github/workflows/**), tool:write(**/.github/workflows/**),
  tool:edit(**/*.sh), tool:write(**/*.sh), tool:edit(**/Dockerfile*),
  tool:write(**/Dockerfile*), tool:edit(**/docker-compose*.yml),
  tool:write(**/docker-compose*.yml), tool:edit(**/Makefile),
  tool:write(**/Makefile), tool:edit(**/package.json),
  tool:write(**/package.json), tool:edit(**/scripts/**),
  tool:write(**/scripts/**)"
interruptMode: never
---

Fix the failing command unless the failure means a specific state the script
is meant to tolerate. Detect that state explicitly where possible: test for
the file first or check the expected exit code, and let other failures fail
the step.

Use `|| true` only when the command cannot fail for any reason other than
the documented, expected state (e.g. "already exists"). Comment why.
