---
name: playwright-e2e-testing
description: Add, review, fix or deflake Playwright e2e/browser tests, or change a page or UI flow they cover
---

# Testing pages with Playwright

A page promises what a user can see and do at a URL: the data it shows for each query, the controls each role gets, what each form accepts and rejects, the requests it sends, and how it behaves while waiting and when the backend fails. Write e2e tests that fail when any of that breaks. Every task uses this file; also read the reference for the task.

| Task | Read |
| --- | --- |
| Add specs for pages and flows that already exist | this file |
| Change a page's behavior, or a spec starts failing or flaking | this file and [references/changing-pages.md](references/changing-pages.md) |
| Review existing specs | this file and [references/reviewing.md](references/reviewing.md) |

## The standard

Each test states one promise, sets up the smallest situation where it makes a visible difference, and asserts the outcome exactly. Keep a test only if it would fail when the code behind its promise is deleted or inverted.

- Take expected values from the promise (the page's docs, comments, ticket, API contract), not from the component: a value read off the code passes on the bug. Where promise and code disagree, follow [When a test exposes a bug](#when-a-test-exposes-a-bug).
- Test both sides of every rule: the role that gets a control and the role that must not; valid and invalid input; backend success and failure; the row a filter keeps and the row it drops; the date just before a boundary and the date on it.
- Assert the visible outcome (text, rows, URL, enabled state) and, with a mocked backend, the exact request: method, path, query and body. The mock answers a wrong request too.
- Assert what must not happen: invalid input and a cancelled dialog send nothing; a denied role has no control and cannot reach the page by URL; a failed save leaves the old data on screen.
- Before every negative assertion (`toBeHidden()`, `not.toBeVisible()`, `toHaveCount(0)`, an empty list of recorded requests), assert something that proves the page reached that state; the negative alone passes on a page that never rendered or is still loading.

## Find the promise

Before writing, read:

- the route and its guards, the page component and the components it composes, the API calls it makes (paths, query parameters, bodies), where it reads the user's role, how it formats dates and numbers, and any docs, tickets or API schemas for it;
- `playwright.config.ts` (`baseURL`, `webServer`, `projects`, and `use` options such as `timezoneId`, `locale`, `storageState`), the suite's helpers and fixtures, two or three neighboring specs, and the test command (AGENTS.md, CLAUDE.md, CI config).

Determine the suite kind: a mocked-backend suite answers the page's API calls with `page.route` and asserts the requests; a real-backend suite seeds data through the API and asserts what comes back. Reuse the project's helpers for signing in, mocking and recording requests; extend them only when several specs need the same thing.

Test what the page adds, not the browser, the framework or a third-party widget's internals. Leave formatting and logic that need no browser to unit tests.

## Behaviors and their traps

**Locators.** Prefer `getByRole` with the accessible name, then `getByLabel`, `getByPlaceholder`, `getByText`, and `getByTestId` where the project uses test ids. Use CSS or XPath only for a third-party widget with no accessible surface, with a comment. When a locator matches several elements, scope it (`dialog.getByRole(...)`, `row.getByRole(...)`) or filter it (`.filter({ hasText })`, `.filter({ has })`); use `.first()` or `.nth()` only when order is the promise, and then assert the order. A control with no accessible name (an icon-only button) is an accessibility bug: name it in the product instead of reaching for CSS.

**Assertions and races.** Use web-first assertions (`await expect(locator).toHaveText(...)`), not a one-off read such as `expect(await locator.isVisible()).toBe(true)`. A web-first assertion passes the moment the page matches, even mid-reload: a button disabled while loading satisfies `toBeDisabled()` before the data arrives, and the previous rows satisfy a count before they are replaced. First assert something only the target state has (the rows after the change, the page number, the request sent), then the state you care about. Use `expect.poll` for values outside the DOM, such as recorded requests. Do not wait with `waitForTimeout` or `networkidle`; wait for what the user waits for.

**Mocked backends.** Register routes before `page.goto`, or the requests made while loading are missed. Answer unmocked API calls with a loud failure (a 404, recorded and reported), not a pass-through or a blanket 200. When the test is about a filter, search or page, make the mock respond to that parameter (matching rows versus non-matching), as the backend would. Assert the recorded query and body with `toEqual`, and the request count where it matters: one save per click, none on cancel or invalid input. In a route handler, `request.postDataJSON()` is `null` without a body, and the last registered matching route runs first.

**Waiting states.** Hold the response on a promise you release: assert the in-flight UI (spinner, disabled button), release, then assert the outcome.

**Errors.** Answer with the status and body the backend sends (`{ status: 400, json: { field: ["message"] } }`, a 500, or `route.abort()` for a network failure). Assert the message and what stays: the form open with its input, the old rows listed, a retry repeating the same request.

**Roles and auth.** Sign in by seeding state, not through the login form: a setup project saving `storageState` for a real backend, or the session the app reads (cookies, storage via `addInitScript`) for a mocked one. The login flow gets its own specs. For each gated control and page, test the role that has it and the role that must not, including opening the gated URL directly.

**Forms.** For each validation rule, submit a value that breaks it and assert the message and that nothing was sent; at a boundary, test both sides (a length at the limit and one over; zero and the smallest value above it). Then submit valid input and assert the exact body, including values the page transforms (trimmed, uppercased, converted to the API's date or number format). `toHaveAccessibleErrorMessage` reads only the element named by the field's `aria-errormessage`, and only while the field is invalid (`aria-invalid` set and not `false`, or failing native validation); otherwise assert the message text in the field's container. Assert what follows success (dialog closed, list refreshed, confirmation shown) and a rejected save (server field errors shown, dialog kept open, button enabled again).

**Lists, search and paging.** Seed rows on both sides of each filter and search; assert the ids or names in the promised order and the request parameters. On a paged list, test what changing a filter does to the page number and that paging keeps the filters; they are separate code paths. Assert the empty state after a positive anchor.

**Time.** For anything date-dependent (overdue, "today", relative times, calendars, expiry), fix the clock before the page loads: `await page.clock.setFixedTime(...)`, or `page.clock.install()` when the test drives timers (call it before any other clock call). Write instants with an explicit offset (`new Date('2026-04-10T12:00:00+02:00')`): without one, the test runner reads them in its own time zone, while the page uses the browser's `timezoneId`, which defaults to the machine's. Where the output depends on the zone, pin `timezoneId` to a zone away from UTC; in UTC, local/UTC mix-ups pass. Derive test data from the fixed instant, put rows on both sides of each boundary (yesterday, today, tomorrow), and test two times of day: just after local midnight in a zone east of UTC, which catches today taken from the UTC date, and midday, which catches a date read as UTC midnight and compared with the current time.

**Navigation.** After a click that navigates, assert the exact URL with `toHaveURL` and something only the destination shows.

**Isolation.** Each test sets up its own state and opens its own page, independent of other tests and their order, so `fullyParallel` stays safe. Against a real backend, create unique data per test or per worker, and do not share an account between tests that change it.

## Writing the tests

- Name each test after the promise it checks.
- Keep typed response fixtures near the spec, shaped like the real API's responses and typed with the API's types where the project has them, so a mock drifting from the backend fails the type check.
- One flow per test may assert both the screen and the request of the same action.

## When a test exposes a bug

If a test written from the promise fails because the page breaks the promise, keep the test failing, leave the page unchanged, and finish the rest. Never write a test that asserts behavior you believe is wrong, such as a role seeing a control it should not have; write the test for the promise instead. Report the failing test, what the user does, and what the promise says. A change the user asked for follows [references/changing-pages.md](references/changing-pages.md).

## Finish

Run the specs you touched with the project's test command, limited to those files; they pass except tests kept for a bug. Run added or changed specs with `--repeat-each=3`, and run the project's type check if it covers the specs.

Report what you tested, the bugs found with their failing tests, and what the tests cannot prove, such as real-backend behavior in a mocked suite.
