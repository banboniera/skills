---
condition:
  - "@ts-ignore"
  - "@ts-nocheck"
  - '@ts-expect-error[ \t]*:?[ \t]*(?:\n|\*/)'
scope:
  "tool:edit(**/*.{ts,tsx,mts,cts,astro}),
  tool:write(**/*.{ts,tsx,mts,cts,astro})"
interruptMode: never
---

# TypeScript exceptions

Never use `@ts-ignore` or `@ts-nocheck`. Reserve `// @ts-expect-error: <why>`
for intentional type errors in tests or verified third-party type bugs.

Otherwise narrow the type, validate untrusted input, fix the declaration
or correct the client's source schema.
