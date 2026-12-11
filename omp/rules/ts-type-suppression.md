---
description: "No @ts-ignore/@ts-nocheck; @ts-expect-error only with a reason"
condition:
  - "@ts-ignore"
  - "@ts-nocheck"
  - '@ts-expect-error[ \t]*:?[ \t]*(?:\n|\*/)'
scope:
  "tool:edit(**/*.{ts,tsx,mts,cts,astro}),
  tool:write(**/*.{ts,tsx,mts,cts,astro})"
interruptMode: never
---

Never use `@ts-ignore` or `@ts-nocheck`.

Keep the type error if it is the point of the test (a type-level test or a
test that passes deliberately invalid input). For other errors, narrow with
`in`/`typeof`/discriminants, parse untrusted data with the project's schema
library, correct the declaration, or fix the generated client input (the
OpenAPI schema) instead of the consumer.

Use `@ts-expect-error` only for those deliberate errors or a third-party type
bug you verified. Write the reason on the same line:
`// @ts-expect-error: <why>`.
