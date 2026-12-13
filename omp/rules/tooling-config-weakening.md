---
condition:
  - '"off"'
  - '\bignore'
  - '\bdisable'
  - '"(strict\w*|no[A-Z]\w*|exactOptional\w*|forceConsistent\w*)"\s*:\s*false'
  - "skipLibCheck"
  - '\bexclude'
  - "ignore_missing_imports"
  - "ignore_errors"
  - 'warn_unused_ignores\s*=\s*false'
  - '\bretries\b'
  - '"recommended"\s*:\s*false'
  - "testTimeout"
  - '\bbail\b'
question:
  'Judging only the added configuration lines shown, without assuming what they
  replaced: do they on their own disable or exclude a lint, type-check, or test
  check (a rule set to "off", an added ignore/exclude entry, a strictness flag
  set to false, added retries, or a raised timeout)?'
scope:
  "tool:edit(**/biome.json), tool:write(**/biome.json),
  tool:edit(**/biome.jsonc), tool:write(**/biome.jsonc),
  tool:edit(**/tsconfig*.json), tool:write(**/tsconfig*.json),
  tool:edit(**/pyproject.toml), tool:write(**/pyproject.toml),
  tool:edit(**/ruff.toml), tool:write(**/ruff.toml), tool:edit(**/.fallowrc*),
  tool:write(**/.fallowrc*), tool:edit(**/vitest.config.*),
  tool:write(**/vitest.config.*), tool:edit(**/playwright.config.*),
  tool:write(**/playwright.config.*), tool:edit(**/vite.config.*),
  tool:write(**/vite.config.*), tool:edit(**/astro.config.*),
  tool:write(**/astro.config.*)"
---

# Preserve check coverage

Compare settings before making or keeping an edit. Change configuration
only when it's the task, to strengthen or correct checks, or to repair
broken tooling. Explain why in the summary.

Fix failing code. Never disable checks, lower severity to warn/info, relax
strictness, add ignores, exclusions or retries, or raise timeouts to pass.
