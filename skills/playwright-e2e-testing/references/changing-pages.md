# Changing a page, and specs that start failing or flaking

Done when the specs assert the requested behavior, every other promise is still tested, and each changed expectation is listed with its reason.

## Before the change

Run the page's specs and keep the result as the baseline for failures that were already there. Find everything that depends on the behavior you change: specs that assert it (search for the route, the labels and button names, the API paths and parameters), other pages that share the component or the API call, and helpers or shared mocks that encode the old contract.

## Test first

Change the specs before any edit to the page, however small the change. Write or update each test to the requested promise and run it: it must fail on the assertion about the behavior, not on a mistyped locator, an unmocked request or a timeout on the wrong page. Then change the page and see it pass. Test the boundary on both sides: when a role gains a control, test that it has it and can use it (the request it sends), and that it still lacks the neighboring ones.

## Traps when changing a page

- **Showing a control is not allowing the action.** When a role gains a button, check the route guard, the API call and any backend check; when it loses one, check that the URL behind it is closed too.
- **A changed request shape changes every mock that answers it.** Update the shared mock or fixture once, and search for specs that assert the old query or body.
- **Renamed labels and texts break locators across the suite.** Search for the old text; a spec that still passes after a rename may assert an absence that is now trivially true.
- **Screenshot and ARIA snapshot baselines change only on purpose.** Run `--update-snapshots` for the affected specs only, and read each updated baseline before keeping it: the update accepts whatever the page shows, regressions included.
- **A loading or error path the change adds needs its own test** with a held or failing response.

## When existing specs fail after the change

Sort every failure into one of three kinds before editing anything:

- **The old promise.** The test asserts exactly the behavior the task changes. Update it to the requested promise in the same change and keep everything else it covered: when a role gains a control, the test that expected it hidden now uses it and checks the request, while the controls that stay hidden keep their assertions. Never delete it or loosen it to "page renders".
- **A regression.** The test asserts something the task did not ask to change: fix the page, not the test.
- **A test of implementation details.** The test pins a CSS class, a DOM structure, an element's position or an internal request order the page never promised. Rewrite it to assert the promise instead of re-pinning the details.

Change a test's expectation only when you can tie it to the requested change.

## When a spec fails and you did not just change the page

Open the trace (`npx playwright show-trace <trace.zip>`, or rerun with `--trace on`) to see the page, network calls and console at each step. Find what changed since the spec last passed: `git log -p` on the page, its components, the API client, the shared helpers and mocks, the config and the dependencies. Sort the failure into the three kinds above:

- intended change: update the spec and cite the commit;
- regression: report it with the commit that caused it; fix it only if the user asked for a fix;
- test of implementation details: rewrite it to its promise.

After a Playwright upgrade, read the release notes between the two versions (browser builds, removed selector engines, changed defaults) and decide for each failing spec whether the app or the test is affected. After a UI library upgrade, report a changed accessible role or name: assistive technology users see it too.

## When a spec flakes

Find the cause; do not fix a flake with retries or a raised timeout. Reproduce it with `--repeat-each=20`, with `--workers=1` versus many, and with the failing run's trace (`trace: 'on-first-retry'` records it in CI). `failOnFlakyTests` makes CI report flakes instead of passing them.

| Symptom | Usual cause | Fix |
| --- | --- | --- |
| Passes alone, fails in the full run | State shared between tests: a module-level variable, a shared account, data another test changes | Each test sets up its own state; unique data per test or worker |
| Fails near midnight, in CI, or on another machine | Machine clock or time zone in the page or the test data | Fixed clock before load, instants with offsets, pinned `timezoneId` |
| An assertion passes or fails depending on timing | A one-off check (`isVisible()`, `count()`, a recorded-request array read immediately), or an assertion the previous or loading state satisfies | Web-first assertions; `expect.poll` for recorded requests; anchor on the target state first |
| A mock sometimes misses | Route registered after navigation, or a service worker answering first | Register routes before `goto`; `serviceWorkers: 'block'` |
| The wrong element is used after a data change | `.first()` or `.nth()` | Scope or filter by content |
| A click does nothing | The page is not interactive yet (hydration) | Wait for the state the user waits for; the product should disable the control until it works |
| A drag or click lands in the wrong place | Coordinates from `boundingBox()` and the mouse | `locator.dragTo()` or a locator action; assert the outcome, not the gesture |

Prove the fix with `--repeat-each` on the spec.

## Report

List:

- the tests you added, each confirmed failing before the change;
- every test whose expectation changed, with the reason (reviewers read this list as the change to the contract);
- any control or page a role gained or lost;
- regressions found, and for a flake its cause;
- the runs before and after.
