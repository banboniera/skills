---
name: vitest-unit-testing
description: Use when writing, fixing or reviewing Vitest unit or component tests, or changing code they cover.
---

# Testing units with Vitest

Each test fails when the unit breaks a promise it makes to its callers: a function's return or refusal for given inputs, what a component shows and calls back with when the user acts, what a hook returns over time and cleans up, what a store sends and holds.

| Task | Read |
| --- | --- |
| Add tests for code that already exists | this file |
| Change code that has tests, or a test starts failing | this file and [references/changing-code.md](references/changing-code.md) |
| Review existing tests | this file and [references/reviewing.md](references/reviewing.md) |

## The standard

A test states one rule the unit promises, sets up the smallest case where the rule makes a visible difference, and asserts the outcome exactly. Keep a test only if deleting or inverting the code behind its rule makes it fail.

- **Expected values come from the promise, not the code.** The promise is what the unit's docs, comments, types, callers and ticket say. Write expected values as literals; never compute them with the unit's own logic. When promise and code disagree, you have found a bug (see "When a test exposes a bug").
- **Test both sides of every rule:** each branch; each boundary and the value just past it (zero and one, the limit and one over, one decimal and two); valid and invalid input; success and failure of every call the unit awaits.
- **Assert the exact outcome:** `toBe` and `toEqual` on whole values, `toHaveBeenCalledExactlyOnceWith` on callbacks and requests, the exact text or state a user sees. `toContain`, `toBeTruthy`, `toHaveBeenCalled()` without arguments, and `expect.objectContaining` where the whole value is the promise pass on wrong results.
- **Give values that could be mixed up different values** (an id and an owner id, a page and a page size, a start and an end).
- **Assert what must not happen:** invalid input submits nothing; a cancelled action calls nothing; a failed request leaves the old state; a denied branch renders no control.
- **Make every assertion run, and anchor every absence.** Await every promise the test starts. An `expect` inside `.then`, `.catch`, a callback or an event handler may never run; use `await expect(promise).rejects...` or `expect.assertions(n)`. Before a `queryBy...` that finds nothing, `not.toHaveBeenCalled()` or an empty list, assert something that proves the rendered or async state was reached.

## Find the promise

Read the unit's docs, comments, types, the modules it imports, and how callers use it (which return values, props and callbacks they rely on). For a component, also its child components and hooks; for a store, the base query, endpoints and tags.

Read how the project tests: `vitest.config` (environment, `globals`, `setupFiles`, `clearMocks`, `restoreMocks`, `unstubGlobals`, aliases), the setup file (global jest-dom matchers, Testing Library cleanup, storage stubs), shared test helpers and mocks, two or three neighboring test files, and AGENTS.md or CLAUDE.md. Reuse the project's helpers, mocks and file layout; add no second convention (a new render wrapper, MSW beside hand-written fetch stubs, snapshots in a suite that has none).

Mock only what the unit reaches outside itself that a test cannot run or control: the network, time, randomness, browser APIs happy-dom lacks, and heavy third-party UI when the project mocks it. Never mock the unit, its own helpers, or the framework wiring; use a real store, real child components and real library code. Test what the unit adds, not React, the router, the UI library or the state library.

## Behaviors and their traps

**Functions.** Put the cases from the promise in `it.each` (or `test.for`), one row per branch and boundary, with literal expected values. Include inputs the function must refuse and what it returns or throws for them (`expect(() => f(x)).toThrow(...)`, awaited `rejects` for async). For formatted output (money, dates, plurals), assert the whole string.

**Components.** Render the component as its caller does. Call `const user = userEvent.setup()` before rendering and `await` every `user.click`, `user.type`, `user.selectOptions`. Query by role and accessible name, then label, then text (`getByRole('button', { name: 'Save' })`, `getByLabelText('Amount')`), not `getByTestId` or `container.querySelector`. Assert what the user sees and what the component calls back with, exactly. Test each branch of conditional rendering, with an anchor before each absence. Use `findBy...` for what appears later, and keep a `waitFor` callback to the one assertion you wait for. Do not wrap `render` or user-event in `act`. React prints act warnings only when `IS_REACT_ACT_ENVIRONMENT` is true, which Testing Library sets only when Vitest globals are on; without it, a run with no warnings proves nothing. Use `fireEvent` only for what user-event cannot express.

**Speed.** `user.type` re-renders the form on every character, so long values in big forms cause timeouts under suite load. When only the final value matters, focus the field with `await user.click(field)` or `await user.clear(field)`, then `await user.paste('Brake shoe')` (`paste` takes no element; it writes into the focused one). Keep `type` when the promise is about each key: input masks, dropped characters, live search or debounce, callbacks on every change. In happy-dom, `getByRole` with a `name` recomputes styles of every candidate's descendants against all injected CSS (antd's CSS-in-JS included), the largest cost in heavy component tests: query inside the smallest container that holds the element (`within(row).getByRole(...)`). Measure before changing `pool`, `isolate` or `deps.optimizer` to speed up a suite: with a large module graph and `vi.mock` they can hang or break tests while gaining little.

**Async actions in components.** When a component awaits a callback or request, control its promise: hold it unresolved to assert the pending state (disabled button, "Saving…"), resolve it to assert success, and reject it the way the backend does to assert the error state, the kept input, and the control enabled again.

**Hooks.** Use `renderHook` with `initialProps` and `rerender` to change arguments, `result.current` for the latest value, and `unmount` for cleanup. Wrap state updates triggered outside Testing Library in `act`. Test the hook through a small component when its promise is about what a user sees.

**Timers and dates.** `vi.useFakeTimers()` in `beforeEach`, `vi.useRealTimers()` in `afterEach`. Fake timers also fake `Date`; `vi.setSystemTime()` sets the clock without firing timers. Advance with `act(() => vi.advanceTimersByTime(ms))`, or `await act(() => vi.advanceTimersByTimeAsync(ms))` when promises run between timers. Test nothing at `delay - 1`, the effect at `delay`, the wait restarting on a new change, and no timers left after unmount (`vi.getTimerCount()`). user-event hangs under plain fake timers, even with its `advanceTimers` option: use `vi.useFakeTimers({ shouldAdvanceTime: true })` with `userEvent.setup({ advanceTimers: vi.advanceTimersByTime })`. The clock then also moves with real time, so assert exact timer boundaries with `advanceTimersByTime` steps, not across user-event calls. A date string without an offset (`new Date('2026-04-10T12:00:00')`) is read in the runner's time zone, and a date-only string (`'2026-04-10'`) as UTC midnight: set the clock in the zone the code works in, and test times of day where local and UTC dates differ (just after and just before midnight).

**Module mocks.** `vi.mock(path, factory)` is hoisted above the imports, so its factory runs before the file's variables exist: create what it needs with `vi.hoisted(() => ...)`. Call `vi.mock` only at the top level; inside a test or function it fails the whole file in Vitest 5. Mock the module path the unit imports; keep the rest of a library with `await vi.importActual(...)` and replace only the boundary. `vi.mocked(fn)` types a mocked import. Use `vi.doMock` with a dynamic `import()` when tests need different factories for one module. For globals, use `vi.stubGlobal` with `vi.unstubAllGlobals()` afterwards, or the project's own stubs.

**Mock state between tests.** Vitest 5 clears call history before every test by default (`clearMocks: true`) but keeps implementations: a `mockReturnValue` or `mockImplementation` from one test leaks into the next unless the project sets `mockReset` or `restoreMocks`. `vi.restoreAllMocks()` restores only `vi.spyOn` spies. Set each test's mock behavior in that test or in `beforeEach`.

**Requests.** Replace `fetch` (or use the project's MSW handlers) and record each request's method, path, query and body from the `Request`. Drive the real API client or RTK Query store with its middleware, then assert the exact requests and what the caller gets back, including the error shape for a failing status. For RTK Query, test the tags: after a mutation, the affected query is fetched again. `fetchBaseQuery` looks `fetch` up on every request, so stubbing after import works; a client that stores `fetch` at import time needs the stub before it is imported.

**Reducers and selectors.** Get the initial state with `reducer(undefined, { type: 'init' })`; for each action, assert the exact state after from a state before, including fields that must not change. Feed selectors state containing the rows they must leave out.

**happy-dom limits.** No layout (`getBoundingClientRect` returns zeros). CSS files imported by components are not loaded, so `toBeVisible` sees only inline styles, `hidden` and `<style>` elements in the document. `matchMedia`, `ResizeObserver` and `IntersectionObserver` exist without doing what a browser does. A test that stubs one of these does not exercise the behavior that depends on it: say so in your report and leave that behavior to an end-to-end test.

**Snapshots.** Use one only for stable serialized output nobody would assert field by field, and prefer small inline snapshots; assert behavior with explicit expectations.

## Writing the tests

- Name each test after the rule it checks. Group with `describe` by unit; keep setup in the test or a small local function unless several files share it.
- Give each test its own render, mocks and data.
- Type fixtures with the real types, so a shape change fails the type check.

## When a test exposes a bug

If a test written from the promise fails because the code breaks it, keep the test as written and failing, leave the code unchanged, and finish the rest. Never add a test that asserts behavior you believe is wrong, such as a control staying disabled after an error it should recover from. Report the failing test, the input, and what the promise says.

## Finish

Run the test files you touched with the project's test command, limited to those files. They pass, except tests kept because they expose a bug, with no unhandled errors or act warnings. Run them again with `--sequence.shuffle`, and run the project's type check if it covers tests.

Report what you tested, the bugs found with their failing tests, and what the tests cannot prove (real layout, a real browser API, the real backend).
