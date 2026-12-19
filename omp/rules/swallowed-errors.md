---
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

# Handle or propagate errors

- Catch specific expected errors where you can notify the user, return a
  typed fallback, retry transient failures or raise a domain error.
- Ignore only expected errors. Catch the exact type and explain in an
  inline comment why it's safe to ignore that error.
- Propagate unexpected errors with their cause. Never just log and continue.
- Revert temporary probes or mutations before finishing.
