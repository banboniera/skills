---
condition:
  - '\b(it|test|describe|bench|suite)\.(skip|only|todo|fixme|fails)\b'
  - "(?<![\\w.])(?<!function )[xf]\x28it|describe|test)\\("
  - '(?m)^[ \t]*@(unittest\.)?skip\b'
  - '\.skipTest\('
  - 'pytest\.mark\.(skip|xfail)\b'
  - 'pytest\.(skip|xfail)\('
scope:
  "tool:edit(**/*.{ts,tsx,mts,cts,js,jsx,mjs,cjs,astro}),
  tool:write(**/*.{ts,tsx,mts,cts,js,jsx,mjs,cjs,astro}), tool:edit(**/*.py),
  tool:write(**/*.py)"
interruptMode: never
---

# Keep tests active

Never focus tests (`.only`, `fit`, `fdescribe`). Never skip or xfail tests
to make a run pass.

If the platform or environment lacks a test prerequisite, guard that test
with a precise condition and reason. Otherwise fix the code or the
incorrect expectation.
