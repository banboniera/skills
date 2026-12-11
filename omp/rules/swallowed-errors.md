---
description: "Never swallow errors; handle them or let them propagate"
condition:
  - 'catch\s*(\([^)]*\))?\s*\{\s*\}'
  - 'except[^:\n]*:\s*\n\s*(pass|\.\.\.|continue)\b'
  - 'except\s*:'
  - 'except\s+(Base)?Exception\b'
astCondition:
  - "$P.catch(() => {})"
  - "$P.catch(($E) => {})"
  - "$P.catch($E => {})"
  - "$P.catch(() => null)"
  - "$P.catch(() => undefined)"
  - "$P.catch(() => [])"
  - "$P.catch(() => false)"
  - "$P.catch(console.log)"
  - "$P.catch(console.error)"
  - "$P.catch(console.warn)"
  - "$P.catch(noop)"
  - "suppress(Exception)"
  - "suppress(BaseException)"
scope:
  "tool:edit(**/*.{ts,tsx,mts,cts,js,jsx,mjs,cjs,astro}),
  tool:write(**/*.{ts,tsx,mts,cts,js,jsx,mjs,cjs,astro}), tool:edit(**/*.py),
  tool:write(**/*.py)"
interruptMode: never
---

- Catch only the specific exception type you expect, at the level that can act
  on it: show the user feedback, return a typed fallback, retry a
  known-transient operation, or translate it to a domain error.
- Let unexpected errors reach the code that reports them: re-raise them,
  wrap them (`raise X from e`), or pass them to the caller. Do not log them
  and continue.
- If a specific failure should be ignored, catch that exact type and state
  why on the same line.
- You may leave a temporary probe or mutation as-is if you revert it before
  finishing.
