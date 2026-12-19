---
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

# Don't mask failures

Fix unexpected failures. For expected ones, check the prerequisite or exit code
and propagate other errors.

Use `|| true` only if the command can fail solely for the expected reason.
Explain in a comment why `|| true` is safe.
