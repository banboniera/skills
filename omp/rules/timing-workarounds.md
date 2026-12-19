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

Wait for a signal, Promise, query state or database commit. When waiting
for a serial read, use a timeout.

- Never delay on the Qt GUI thread or in request paths, even with zero-delay
  timers.
- Elsewhere, allow real delays only in these cases:
  - Protocol or device requirements: cite the requirement.
  - Polling or backoff in a background task or thread: name the interval.
  - Temporary probes: revert them before finishing.
- Instead of calling `processEvents()`, move blocking work to a `QThread`
  or `QThreadPool` worker that reports back via signals.
- In tests, await observable state or advance fake time. For platform clock
  tests, explain why fake time cannot work.
- Django/pytest: freeze time with time-machine, freezegun or a patch to
  `django.utils.timezone.now`. For Celery and `on_commit`, use
  `captureOnCommitCallbacks(execute=True)`. Simulate hardware.
