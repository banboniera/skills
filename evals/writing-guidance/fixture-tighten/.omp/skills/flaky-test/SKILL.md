---
name: flaky-test
description: Use when a test passes and fails on the same code, or CI is red on a test that passes locally.
---

# Flaky tests

Goal: the test's failure is reproduced and its cause named, or the test is
quarantined with a tracking issue.

1. Reproduce: `npm test -- <file> --repeat 50 --seed <seed from the CI log>`.
   No failure in 50 runs: report the seed and stop; do not quarantine.
2. Name the shared state the failing run saw (clock, port, temp dir, test
   order) with the line that reads it.
3. Fix the test, not the timeout: raising `testTimeout` hides the cause.
4. Quarantine only with a GitHub issue: add the test id to
   `test/quarantine.json` with the issue URL. The CI job `quarantine-audit`
   fails on entries without one.
5. Report the seed, the cause with file:line, and the fix or the issue URL.
