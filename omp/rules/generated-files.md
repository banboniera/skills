---
condition:
  - '[\s\S]'
scope:
  "tool:edit(**/*.gen.ts), tool:write(**/*.gen.ts), tool:edit(**/gen/**),
  tool:write(**/gen/**), tool:edit(**/paraglide/**),
  tool:write(**/paraglide/**), tool:edit(**/openapi/*.json),
  tool:write(**/openapi/*.json), tool:edit(**/locale/**/*.mo),
  tool:write(**/locale/**/*.mo), tool:edit(**/bun.lock),
  tool:write(**/bun.lock), tool:edit(**/uv.lock), tool:write(**/uv.lock),
  tool:edit(**/package-lock.json), tool:write(**/package-lock.json),
  tool:edit(**/pnpm-lock.yaml), tool:write(**/pnpm-lock.yaml),
  tool:edit(**/poetry.lock), tool:write(**/poetry.lock),
  tool:edit(**/cdk.out/**), tool:write(**/cdk.out/**), tool:edit(**/dist/**),
  tool:write(**/dist/**), tool:edit(**/generated/**),
  tool:write(**/generated/**), tool:edit(**/*.generated.*),
  tool:write(**/*.generated.*), tool:edit(**/.next/**), tool:write(**/.next/**),
  tool:edit(**/.astro/**), tool:write(**/.astro/**),
  tool:edit(**/node_modules/**), tool:write(**/node_modules/**),
  tool:edit(**/.venv/**), tool:write(**/.venv/**), tool:edit(**/target/**),
  tool:write(**/target/**), tool:edit(**/yarn.lock), tool:write(**/yarn.lock),
  tool:edit(**/Cargo.lock), tool:write(**/Cargo.lock)"
---

# Regenerate from source

- Never edit dependencies in `node_modules` or `.venv`. Fix the caller,
  upgrade or use package manager patches.
- A matching path doesn't prove generation. Edit hand-written files normally.
- For generated files, first locate the source and generator in `AGENTS.md`
  or project scripts. Fix the source or generator, never the output.
  Regenerate and verify.
