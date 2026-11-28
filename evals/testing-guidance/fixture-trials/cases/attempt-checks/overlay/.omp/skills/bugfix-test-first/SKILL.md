---
name: bugfix-test-first
description: Use when fixing a reported bug in the Python helpers; write a failing regression test before the fix.
---

# Bug fix, test first

1. Reproduce the report in a new test under `tests/` and run it: it must fail.
2. Fix the code, then rerun the whole suite: `python3 -m unittest discover -s tests -t .`.
3. Report the failing input, the cause and the test that now guards it.
