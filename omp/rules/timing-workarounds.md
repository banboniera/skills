---
description:
  "No sleeps, zero-delay timers, or processEvents to paper over ordering bugs"
condition:
  - '\btime\.sleep\('
  - '\basyncio\.sleep\('
  - 'new Promise\([^\n]*setTimeout'
  - 'processEvents\('
  - 'QTimer\.singleShot\(\s*0\b'
  - 'setTimeout\([^;]*,\s*0\s*\)'
  - 'requestAnimationFrame\(\s*\(\)\s*=>\s*setTimeout'
scope:
  "tool:edit(**/*.{ts,tsx,mts,cts,js,jsx,mjs,cjs,astro}),
  tool:write(**/*.{ts,tsx,mts,cts,js,jsx,mjs,cjs,astro}), tool:edit(**/*.py),
  tool:write(**/*.py)"
interruptMode: never
---

- Qt: never `QApplication.processEvents()` to keep the UI alive; it re-enters
  the event loop. Move blocking work to a `QThread`/`QThreadPool` worker and
  report back with signals.
- Never schedule a delay, even a zero-delay timer, on the Qt GUI thread or in
  a request path. Elsewhere, use a real delay only for a protocol or device
  spec requirement (cite it), a polling/backoff interval in a background
  thread or task (name the constant), or a temporary probe you revert before
  finishing. Timers driven by fake time in tests are not real delays.
- When a delay is not allowed, wait for the event or state the code needs:
  a signal/slot, a Promise, a query's `isSuccess`, a DB commit
  (`transaction.on_commit`) or a serial read with a timeout.
