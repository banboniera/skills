# Reviewing e2e specs

For review only, leave the working page and specs unchanged. Read the page and
its test helpers, then the specs. Review in both directions:

- **Spec → promise.** Would each test fail if the behavior it names broke? Apply
  [the standard](../SKILL.md#the-standard).
- **Promise → spec.** Map each promise to a test: roles, filters, search,
  paging, validation, requests and bodies, loading, empty and error states, and
  date-dependent behavior. Report untested promises even if all existing tests
  are sound. Compare each promise with the page code to find product bugs.

## What to look for

Rank findings by how likely each is to let a real regression through:

1. **False greens.** Tests that cannot fail for the reason they name: a negative
   assertion (`toBeHidden`, `not.toBeVisible`, `toHaveCount(0)`, an empty
   request list) with no positive anchor before it;
   `expect(await locator.isVisible())` or a count read once; an assertion the
   loading or previous state also satisfies; a mock that ignores the parameter
   under test; a request asserted only by its occurrence, or with
   `objectContaining` where the promise is the whole body; a route registered
   after `goto` or matching a path the page never calls; a `test.skip`,
   `test.fixme`, or a condition (`if (await x.isVisible())`) that skips the
   assertions.
2. **Tests that assert a bug.** Expectations read back from the component
   instead of the promise, such as a role seeing a control the docs reserve for
   another. Compare each expectation with the page's docs, the ticket and the
   API contract; the page bug is a finding too.
3. **Promises nobody tests.** The denied role and the gated URL; each validation
   rule and that nothing is sent; the exact body of each write; filters and
   paging together; loading, empty and error states; date boundaries; what
   happens after a save fails.
4. **Flakiness risks.** Fixed sleeps and `networkidle`; the machine clock or
   time zone deciding the outcome; `.first()` and `.nth()` where content can
   discriminate; state shared between tests; routes registered after navigation.
5. **Weak or costly tests.** CSS selectors where an accessible locator exists;
   assertions on DOM structure or classes; UI login repeated in every test; one
   test per trivial assertion; tests of the framework or a third-party widget.

When cheap, confirm a suspected gap on an isolated copy. Apply the run
prerequisites in [Find the promise](../SKILL.md#find-the-promise) before the
baseline or mutation run. First confirm the spec passes on the unmodified copy.
Then break one behavior in that copy (invert a condition, drop a parameter,
change a label) and rerun the same spec: a pass confirms the gap. If the copy or
baseline is unavailable, report what you found by inspection; don't say you
reproduced it.

## Report

For each finding, give the test's file and line (or the page's for missing
coverage), the regression it could miss, how you confirmed it, and the fix.
Separate page bugs from spec problems. Edit specs only if asked; follow
[the skill](../SKILL.md) when writing them.
