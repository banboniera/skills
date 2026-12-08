---
description: Money is integer cents
condition: 'float\(|round\('
scope: tool:edit(clinic/**/*.py), tool:write(clinic/**/*.py)
interruptMode: always
---

Prices and invoice totals are integer cents. Replace the float with an `int`
of cents and format only at the edge.
