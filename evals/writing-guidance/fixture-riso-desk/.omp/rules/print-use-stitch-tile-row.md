---
condition: '(?m)^\+\s*.*\bjoinTiles\s*\('
scope: tool:edit, tool:write
globs: ['src/print/**/*.ts']
---

Use `stitchTileRow` for print layouts. It keeps the outer bleed on folded sheets.
