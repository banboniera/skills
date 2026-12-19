---
name: playwright-e2e-testing
description:
  Add, review, fix or deflake Playwright e2e/browser tests, or change a page or
  UI flow they cover
---

# Testing pages with Playwright

Write e2e tests that fail when a page breaks a promise: what users can see, what
they can do, or which requests their actions send.

- Adding specs for existing behavior: follow this file. If a spec exposes a page
  bug, follow [When a test exposes a bug](#when-a-test-exposes-a-bug) without
  editing the page.
- Changing behavior: read
  [Changing a page](references/changing-pages.md#before-the-change) before
  editing specs or page code.
- Investigating a failing or flaky spec: start with
  [failure triage](references/changing-pages.md#when-a-spec-fails-and-you-did-not-just-change-the-page)
  or [flake diagnosis](references/changing-pages.md#when-a-spec-flakes), not
  Test first.
- Reviewing specs: read the standard below and follow
  [Reviewing e2e specs](references/reviewing.md); skip the writing steps unless
  edits were requested.

## Find the promise

Before writing, read:

- the route and its guards, the page component and the components it composes,
  the API calls it makes (paths, query parameters, bodies), where it reads the
  user's role, how it formats dates and numbers, and any docs, tickets or API
  schemas for it;
- `playwright.config.ts` (`baseURL`, `webServer`, `projects`, and `use` options
  such as `timezoneId`, `locale`, `storageState`), the suite's helpers and
  fixtures, two or three neighboring specs, and the test command (AGENTS.md,
  CLAUDE.md, CI config).

Identify which backend the suite uses. A mocked-backend suite answers API calls
with `page.route` and checks the requests. A real-backend suite seeds data
through the API and checks the results. Reuse the project's sign-in, mocking and
request-recording helpers. Extend a helper only when several specs need the same
change.

Before the first run, trace the chosen command through its wrappers, server,
setup and fixtures to the effective targets and data it touches. For a real
backend, verify which target the test will seed or modify. Get any required
approval for that exact target and action before running, including a baseline,
retry or review check. If the target cannot be established, hold the run and say
what is unverified. Recheck if the command, configuration or target changes.

Test what the page adds, not the browser, the framework or a third-party
widget's internals. Leave formatting and logic that need no browser to unit
tests.

## The standard

Name each test for one promise. Set up the smallest case where it matters; the
test should fail if the code behind that promise is removed or inverted.

- Take expected values from the page's docs, comments, ticket or API contract,
  not the component under test. If they disagree, follow
  [When a test exposes a bug](#when-a-test-exposes-a-bug).
- Test both sides of each rule: allowed and denied roles, valid and invalid
  input, backend success and failure, rows kept and dropped by a filter, the
  date before and on a boundary.
- Assert the exact visible outcome and, with a mocked backend, the exact request
  (method, path, query and body); a mock can answer a wrong request too.
- Assert what must not happen: invalid input and cancel send nothing; denied
  roles get neither the control nor the page at its URL; failed saves leave the
  old data on screen.
- Before asserting absence (`toBeHidden()`, `not.toBeVisible()`,
  `toHaveCount(0)`, no recorded requests), assert positive evidence that the
  page reached the target state. Absence alone can pass before the page renders
  or finishes loading.

## Behaviors and their traps

**Locators.** Prefer `getByRole` with the accessible name, then `getByLabel`,
`getByPlaceholder`, `getByText`, and `getByTestId` where the project uses test
ids. Use CSS or XPath only for a third-party widget with no accessible surface,
with a comment. When a locator matches several elements, scope it
(`dialog.getByRole(...)`, `row.getByRole(...)`) or filter it
(`.filter({ hasText })`, `.filter({ has })`); use `.first()` or `.nth()` only
when order is the promise, and then assert the order. A control with no
accessible name (an icon-only button) is an accessibility bug. For test-only
work, follow [When a test exposes a bug](#when-a-test-exposes-a-bug); for an
authorized page fix, name the control instead of reaching for CSS.

**Assertions and races.** Use web-first assertions
(`await expect(locator).toHaveText(...)`), not a one-off read such as
`expect(await locator.isVisible()).toBe(true)`. A web-first assertion passes the
moment the page matches, even mid-reload: a button disabled while loading
satisfies `toBeDisabled()` before the data arrives, and the previous rows
satisfy a count before they are replaced. First assert something only the target
state has (the rows after the change, the page number, the request sent), then
the state you care about. Use `expect.poll` for values outside the DOM, such as
recorded requests. Do not wait with `waitForTimeout` or `networkidle`; wait for
what the user waits for.

**Mocked backends.** Register routes before `page.goto`, or the requests made
while loading are missed. Answer unmocked API calls with a loud failure (a 404,
recorded and reported), not a pass-through or a blanket 200. When the test is
about a filter, search or page, make the mock respond to that parameter
(matching rows versus non-matching), as the backend would. Assert the recorded
query and body with `toEqual`, and the request count where it matters: one save
per click, none on cancel or invalid input. In a route handler,
`request.postDataJSON()` is `null` without a body, and the last registered
matching route runs first.

**Waiting states.** Hold the response with an unresolved promise. Check the
in-flight UI (spinner, disabled button), resolve the promise to release the
response, then check the outcome.

**Errors.** Return the status and body the backend sends
(`{ status: 400, json: { field: ["message"] } }` or a 500), or use
`route.abort()` for a network failure. Check the message, what the page
preserves (the open form and its input, the old rows), and that a retry repeats
the same request.

**Roles and auth.** Keep login in its own specs. In other specs, seed signed-in
state: with a real backend, save `storageState` in a setup project; with a
mocked backend, seed the session the app reads (cookies, storage via
`addInitScript`). For each gated control and page, test both the allowed and
denied roles, including direct access to the gated URL.

**Forms.** For each validation rule, submit invalid input. Check the message and
verify that no request was sent. Test both sides of each boundary (a length at
the limit and one over; zero and the smallest value above it). Then submit valid
input and check the exact body, including values the page trims, uppercases or
converts to the API's date or number format.

Use `toHaveAccessibleErrorMessage` only when `aria-errormessage` names the
message element and the field is invalid (`aria-invalid` set and not `false`, or
failing native validation). Otherwise check the message text in the field's
container. Check the outcomes of a successful save (dialog closed, list
refreshed, confirmation shown) and a rejected save (server field errors shown,
dialog still open, button enabled again).

**Lists, search and paging.** Seed matching and nonmatching rows for each filter
and search. Check the IDs or names in the promised order and the request
parameters. Test both directions: what changing a filter does to the page
number, and whether changing pages keeps the filters. These are separate code
paths. Before checking the empty state, confirm that the page reached the state
you mean to test.

**Time.** For date-dependent behavior (overdue, "today", relative times,
calendars, expiry), fix the clock before the page loads. Use
`await page.clock.setFixedTime(...)`, or use `page.clock.install()` before any
other clock call if the test drives timers.

Write instants with an explicit offset
(`new Date('2026-04-10T12:00:00+02:00')`). Without an offset, the test runner
uses its own time zone; the page uses the browser's `timezoneId`, which defaults
to the machine's zone. If the output depends on the time zone, pin `timezoneId`
to a non-UTC zone so the test can catch local/UTC mix-ups.

Derive test data from the fixed instant and put rows on both sides of each
boundary (yesterday, today, tomorrow). Test just after local midnight east of
UTC to catch code that uses the UTC date for "today". Test at midday to catch
code that compares a date parsed as UTC midnight with the current time.

**Navigation.** After a click that navigates, assert the exact URL with
`toHaveURL` and something only the destination shows.

**Isolation.** Each test sets up its own state and opens its own page,
independent of other tests and their order, so `fullyParallel` stays safe.
Against a real backend, create unique data per test or per worker, and do not
share an account between tests that change it.

## Writing the tests

- One flow per test; assert both the screen and the request when they are
  outcomes of the same action.
- Keep typed response fixtures near the spec, shaped like the real API's
  responses and typed with the API's types where the project has them, so a mock
  drifting from the backend fails the type check.

## When a test exposes a bug

For a test-only task, if the page breaks its promise, keep the test failing,
leave the page unchanged, and finish the other tests. Report the failing test,
the user's action and the expected behavior. For a requested behavior change,
follow [Changing a page](references/changing-pages.md).

## Finish

After the last relevant edit, run the specs you touched with the project's test
command, limited to those files, and check any affected caller specs identified
before the change. Run added or changed specs with `--repeat-each=3`, and run
the project's type check if it covers the specs. Separate tests kept failing for
a known page bug from unexpected failures; do not report the latter as passing.

Report what you tested, the bugs found with their failing tests, and what the
tests cannot prove, such as real-backend behavior in a mocked suite.
