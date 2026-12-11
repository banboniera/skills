---
description:
  "No sleeps or fixed waits in tests; wait on conditions or fake time"
condition:
  - 'waitForTimeout\('
  - '\btime\.sleep\('
  - '\basyncio\.sleep\('
  - '\bsetTimeout\('
  - 'Bun\.sleep\('
  - 'new Promise\(\s*\(?\s*r(esolve)?\s*\)?\s*=>\s*setTimeout'
scope:
  "tool:edit(**/*.{test,spec}.{ts,tsx,mts,js,jsx}),
  tool:write(**/*.{test,spec}.{ts,tsx,mts,js,jsx}),
  tool:edit(**/e2e/**/*.{ts,tsx}), tool:write(**/e2e/**/*.{ts,tsx}),
  tool:edit(**/test/**/*.{ts,tsx}), tool:write(**/test/**/*.{ts,tsx}),
  tool:edit(**/tests/**/*.py), tool:write(**/tests/**/*.py),
  tool:edit(**/test_*.py), tool:write(**/test_*.py), tool:edit(**/*_test.py),
  tool:write(**/*_test.py)"
interruptMode: never
---

Keep a timer that runs under fake time. A temporary probe is fine if you
revert it before finishing. For other waits, pick the observable condition
or put the clock under test control:

- Playwright: use web-first assertions (`await expect(locator).toBeVisible()`,
  `toHaveURL`, `expect.poll`) and locator auto-waiting; never
  `page.waitForTimeout`.
- Vitest/Testing Library: for time-dependent behavior use
  `vi.useFakeTimers()` + `vi.advanceTimersByTime()`; otherwise use
  `findBy*`/`waitFor` on a real condition.
- Django/pytest: pin the clock with the project's time-machine or freezegun,
  or patch `django.utils.timezone.now`; for Celery and `on_commit` use
  `captureOnCommitCallbacks(execute=True)`; drive hardware through the
  simulator, not delays.
