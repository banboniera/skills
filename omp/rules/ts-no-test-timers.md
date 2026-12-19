---
condition:
  - 'waitForTimeout\('
  - '\bsetInterval\('
  # timing-workarounds owns zero delays, Promise sleeps and frame callbacks.
  - '(?<!new
    Promise\([^\n]*)(?<!requestAnimationFrame\(\s*\(\)\s*=>\s*)\bsetTimeout\((?![^;]*,\s*0\s*\))'
  - 'Bun\.sleep\('
scope:
  "tool:edit(**/*.{test,spec}.{ts,tsx,mts,js,jsx}),
  tool:write(**/*.{test,spec}.{ts,tsx,mts,js,jsx}),
  tool:edit(**/e2e/**/*.{ts,tsx}), tool:write(**/e2e/**/*.{ts,tsx}),
  tool:edit(**/test/**/*.{ts,tsx}), tool:write(**/test/**/*.{ts,tsx})"
interruptMode: never
---

# Control time in tests

Await observable state or use fake time. Keep timers already under fake time.
For platform clock integration tests, explain why fake time cannot work.

- Playwright: use locator auto-waiting and web-first assertions or
  `expect.poll`, never `page.waitForTimeout`.
- Vitest/Testing Library:
  - To control timers, use `vi.useFakeTimers()` and `vi.advanceTimersByTime()`.
  - To wait for observable state, use `findBy*` or `waitFor`.

Revert temporary probes before finishing.
