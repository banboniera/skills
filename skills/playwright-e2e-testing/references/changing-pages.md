# Changing a page, and specs that start failing or flaking

For an authorized change, finish when the specs prove the requested behavior,
preserve the rest of the coverage, and each changed expectation has a reason.
For investigation only, start at failure or flake triage below and report
without editing.

## Before the change

1. Establish the requested promise and approvals, including any external
   contract change. Find the affected specs (search for the route, labels and
   button names, API paths and parameters), other pages that share the component
   or API call, and helpers or shared mocks that encode the old contract. Choose
   the baseline and final checks for these paths before editing any of them.
2. Follow [Find the promise](../SKILL.md#find-the-promise) before the first test
   command. On the unchanged page, run the relevant specs and record failures
   already present. Keep that baseline separate from failures introduced during
   the change. Reuse equivalent evidence already obtained for this state; if the
   baseline is blocked, report the gap.

## Test first

Before editing the page, write or update the specs to the requested promise.
Test both sides of the boundary. When a role gains a control, check that it can
see and use the control, that using it sends the expected request, and that
neighboring controls already denied to the role remain unavailable. On the
unchanged page, confirm the spec fails on the behavior under change, not on a
mistyped locator, an unmocked request or a timeout on the wrong page. If it
fails for the wrong reason, fix the check first. If it passes, confirm that it
exercises the promise. If the promise already holds, report it rather than
changing the page to manufacture a difference.

Change the page only after confirming the relevant failure, then rerun the specs
to confirm they pass. An existing failure counts as red if it already shows that
the page breaks the exact promise the fix must restore.

## Traps when changing a page

- **Showing a control is not allowing the action.** When a role gains a button,
  check the route guard, the API call and any backend check; when it loses one,
  check that the URL behind it is closed too.
- **A changed request shape changes every mock that answers it.** Update the
  shared mock or fixture once, and search for specs that assert the old query or
  body.
- **Renamed labels and texts break locators across the suite.** Search for the
  old text; a spec that still passes after a rename may assert an absence that
  is now trivially true.
- **Screenshot and ARIA snapshot baselines change only on purpose.** After
  establishing red and implementing the authorized change, triage the
  differences. Run `--update-snapshots` only for specs whose promised output
  changed. Read each updated baseline before keeping it: the update accepts
  whatever the page shows, regressions included. Verify with a normal run after
  the update.
- **A loading or error path the change adds needs its own test** with a held or
  failing response.

## When existing specs fail after the change

Sort every failure into one of three kinds before editing anything:

- **The old promise.** Update the changed expectation and keep the rest of the
  coverage. If a role gains a control, replace its hidden assertion with use of
  the control and a request check; keep assertions for controls that stay
  hidden. Do not delete the test or reduce it to a render check.
- **A regression.** The test asserts something the task did not ask to change:
  fix the page, not the test.
- **A test of implementation details.** The test pins a CSS class, a DOM
  structure, an element's position or an internal request order the page never
  promised. Rewrite it to assert the promise instead of re-pinning the details.

## When a spec fails and you did not just change the page

Open the trace (`npx playwright show-trace <trace.zip>`) to see the page,
network calls and console at each step. If a trace is needed, follow
[Find the promise](../SKILL.md#find-the-promise) before rerunning with
`--trace on`. Find what changed since the spec last passed: `git log -p` on the
page, its components, the API client, the shared helpers and mocks, the config
and the dependencies. After a Playwright upgrade, read the release notes between
the two versions (browser builds, removed selector engines, changed defaults)
before deciding whether the app or the test is affected. After a UI library
upgrade, report a changed accessible role or name: assistive technology users
see it too.

Classify the failure using the three kinds above before editing. For
investigation only, report the classification and cause. For a requested fix:

- Intended change: update the spec and cite the commit.
- Regression: report the commit that caused it and follow
  [Before the change](#before-the-change) and [Test first](#test-first) to fix
  the page.
- Test of implementation details: rewrite the spec to check the page's promise.

## When a spec flakes

Find the cause; do not fix a flake with retries or a raised timeout. Use the
failing run's trace when available (`trace: 'on-first-retry'` records it in CI).
If you need a reproducer, follow
[Find the promise](../SKILL.md#find-the-promise) before running the affected
spec with `--repeat-each=20`, once with `--workers=1` and once with many. Record
which condition reproduces the failure. If it does not recur, report what you
observed rather than claiming a cause or fix. `failOnFlakyTests` makes CI report
flakes instead of passing them.

Apply a fix only when requested.

| Symptom                                           | Usual cause                                                                                                                                    | Fix                                                                                          |
| ------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| Passes alone, fails in the full run               | State shared between tests: a module-level variable, a shared account, data another test changes                                               | Each test sets up its own state; unique data per test or worker                              |
| Fails near midnight, in CI, or on another machine | Machine clock or time zone in the page or the test data                                                                                        | Fixed clock before load, instants with offsets, pinned `timezoneId`                          |
| An assertion passes or fails depending on timing  | A one-off check (`isVisible()`, `count()`, a recorded-request array read immediately), or an assertion the previous or loading state satisfies | Web-first assertions; `expect.poll` for recorded requests; anchor on the target state first  |
| A mock sometimes misses                           | Route registered after navigation, or a service worker answering first                                                                         | Register routes before `goto`; `serviceWorkers: 'block'`                                     |
| The wrong element is used after a data change     | `.first()` or `.nth()`                                                                                                                         | Scope or filter by content                                                                   |
| A click does nothing                              | The page is not interactive yet (hydration)                                                                                                    | Wait for the state the user waits for; the product should disable the control until it works |
| A drag or click lands in the wrong place          | Coordinates from `boundingBox()` and the mouse                                                                                                 | `locator.dragTo()` or a locator action; assert the outcome, not the gesture                  |

For investigation only, report and stop. For a page fix, follow
[Before the change](#before-the-change) and [Test first](#test-first); for a
spec fix, preserve the promise. Repeat the reproducer with `--repeat-each` on
the spec after the fix.

## Report

If you made changes, use [Finish](../SKILL.md#finish) after the last relevant
edit; reuse checks already run on that state.

- Tests added and confirmed failing before the change.
- Each changed expectation and its reason.
- Each control or page a role gained or lost.
- Regressions found and the cause of any flake.
- Before and after runs.
