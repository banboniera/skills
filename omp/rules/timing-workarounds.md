---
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

# Synchronize on state

Wait for a signal, Promise, query state, commit or serial read with a timeout.

- Never delay on the Qt GUI thread or in request paths, even with zero-delay
  timers. Replace `processEvents()` with a `QThread` or `QThreadPool` worker
  that reports back via signals.
- Elsewhere, allow real delays only for cited protocol or device requirements,
  named background polling or backoff intervals, or probes reverted before
  finishing.
- In tests, await observable state or advance fake time. For platform clock
  tests, explain why fake time cannot work.
- Django/pytest: freeze time with time-machine, freezegun or a patch to
  `django.utils.timezone.now`. For Celery and `on_commit`, use
  `captureOnCommitCallbacks(execute=True)`. Simulate hardware.
