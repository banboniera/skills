---
condition:
  - '(?m)^[ \t]*(?://|\{?/\*+|\*)[ \t]*biome-ignore-(?:all|start)[ \t]+lint(?=[:/ \t])'
  - '(?m)^[ \t]*(?://|\{?/\*+|\*)[ \t]*biome-ignore[ \t]+lint(?:/[A-Za-z0-9_-]+)?[ \t]*:'
  - '(?m)^[ \t]*(?://|\{?/\*+|\*)[ \t]*eslint-disable(?=[ \t]|\*/)'
  - '(?m)^[ \t]*(?://|\{?/\*+|\*)[ \t]*fallow-ignore-file[ \t]*(?:--|\*/|\n)'
scope:
  "tool:edit(**/*.{ts,tsx,mts,cts,js,jsx,mjs,cjs,astro}),
  tool:write(**/*.{ts,tsx,mts,cts,js,jsx,mjs,cjs,astro}),
  tool:edit(**/*.{json,jsonc,css}), tool:write(**/*.{json,jsonc,css})"
interruptMode: never
---

# Lint exceptions

Formatter directives are exempt. Fix lint findings. Suppress only false
positives, one rule on one line, with a reason:

- `// biome-ignore lint/<group>/<rule>: <why>`
- `// eslint-disable-next-line <rule> -- <why>`
- `// fallow-ignore-next-line <issue-type> -- <why>`
