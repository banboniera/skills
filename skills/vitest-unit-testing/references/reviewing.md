# Reviewing unit tests

For review only, leave the working code and tests unchanged. Read the unit, its
promises and the project's test setup before the tests. Review in both
directions:

- For each test, apply [the standard](../SKILL.md#the-standard): would a
  regression in the rule it names fail the test?
- For each promised rule, find the test that proves it and check the
  implementation against the promise. Report missing tests and code bugs
  separately.

## What to look for

Rank findings by how likely each is to let a real regression through:

1. **False greens:** skipped or unawaited assertions; absence without proof the
   relevant state was reached; partial or truthy checks of exact outcomes; mocks
   that supply the result instead of running the unit; expectations copied from
   the unit; equal inputs that hide swapped values.
2. **Tests that assert a bug:** expectations conflict with the docs, types or
   callers.
3. **Missing coverage:** boundaries and their neighbors, refused input and
   forbidden side effects, awaited failures, conditional rendering, pending
   states, cleanup and request variants.
4. **Flakiness:** real timers, sleeps or time zones; mocks, globals, timers or
   other state that leaks across tests.
5. **Weak or costly tests:** event shortcuts, implementation selectors,
   unnecessary `act`, snapshots in place of behavior assertions, tests of
   library behavior or mocks of the unit's own helpers.

When cheap, confirm a suspected gap on an isolated copy. Apply the run
prerequisites in [Find the promise](../SKILL.md#find-the-promise) before the
baseline or mutation run. First confirm the test passes on the unmodified copy.
Then break one rule in that copy (invert a condition, drop a parameter or change
a boundary) and rerun the same test: a pass confirms the gap. If the copy or
baseline is unavailable, report what you found by inspection; don't say you
reproduced it.

## Report

For each finding, give the test's file and line (or the code's for a coverage
gap), the regression it could miss, the evidence and the concrete fix. List code
bugs separately. Edit tests only if asked, following [SKILL.md](../SKILL.md).
