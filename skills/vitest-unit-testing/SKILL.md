---
name: vitest-unit-testing
description:
  Use when writing, fixing or reviewing Vitest unit or component tests, or
  changing code they cover.
---

# Testing units with Vitest

The tests are done when each would fail if the unit broke the rule that callers
rely on.

| Task                                   | Read                                                                                                                                                                                                    |
| -------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Add tests for code that already exists | This file; if a test exposes a bug, follow [When a test exposes a bug](#when-a-test-exposes-a-bug) without editing production code                                                                      |
| Change code that has tests             | This file and [Before the change](references/changing-code.md#before-the-change), before editing tests or production code                                                                               |
| Investigate a failing or flaky test    | [Failure triage](references/changing-code.md#when-a-test-fails-and-you-did-not-just-change-the-code) or [flake diagnosis](references/changing-code.md#when-a-test-fails-only-sometimes), not Test first |
| Review existing tests                  | The standard below and [Reviewing unit tests](references/reviewing.md); skip the writing steps unless edits were requested                                                                              |

## Find the promise

Read the unit's docs, types, comments, imports and callers. For a component,
read its children and hooks; for a store, read the base query, endpoints and
tags. Identify what callers rely on: returns, refusals, visible state,
callbacks, requests and cleanup.

Read AGENTS.md or CLAUDE.md, the Vitest config and setup files, shared helpers
and mocks, and two or three neighboring tests. Check the environment, aliases,
globals, matchers, cleanup and mock reset settings. Reuse the project's helpers,
mocks and file layout.

Before running tests, trace the project's command through its wrappers, setup
and teardown. Check the effective targets of any fixtures or integration helpers
that write data or contact external services. Get any required approval for the
exact target and action before the first run, including a baseline, retry or
review check. If the target cannot be established, hold the run and say what is
unverified. Recheck if the command, configuration or target changes.

## The standard

Use the smallest case that exposes one rule. Keep the test only if breaking that
rule would make it fail.

- **Take literal expectations from the promise**, not the unit's logic. If the
  code disagrees, see [When a test exposes a bug](#when-a-test-exposes-a-bug).
- **Cover both sides:** each promised branch, each boundary and the value just
  past it, valid and invalid input, and success and failure of each awaited
  call.
- **Assert exact outcomes:** `toBe` or `toEqual` for whole values;
  `toHaveBeenCalledExactlyOnceWith` for one exact callback or request. Partial
  and truthiness checks are too weak when the full result is promised. Use
  distinct values for inputs that the unit could swap.
- **Assert side effects that must not happen:** no submit on invalid input, no
  call on cancel, no state change on failure, no control in a denied branch.
  Before checking an absence, assert a positive result proving the relevant
  state was reached.
- **Make every assertion run:** await test-started promises and interactions;
  use `await expect(promise).rejects...` for rejections or
  `expect.assertions(n)` if assertions must run in callbacks.

## Writing the tests

- Name tests for their rules. Group by unit with `describe`; keep setup local
  unless several files share it.
- Give each test its own render, mocks and data. Type fixtures with the real
  types.
- Mock only boundaries the test cannot run or control: network, time,
  randomness, missing browser behavior and heavy third-party UI the project
  already mocks. Use real unit helpers, store, child components and framework
  wiring. Assert what the unit adds, not the library.

## Behaviors and their traps

**Functions.** Use `it.each` or `test.for` for branches and boundaries. Include
refused inputs and their exact result (`expect(() => f(x)).toThrow(...)` or
awaited `rejects`). Assert the whole formatted string.

**Components.** Render as a caller would. Set up `userEvent` before rendering
and await each interaction. Query by role and accessible name, then label, then
text. Use `findBy...` for delayed results and one assertion per `waitFor`
callback. Use `fireEvent` only when user-event cannot express the action. Do not
wrap `render` or user-event in `act`. Check whether setup enables
`IS_REACT_ACT_ENVIRONMENT`; without it, no act warnings does not prove all work
was awaited.

**Speed.** For long inputs, when only the final value matters and paste is
equivalent, focus with `await user.click(field)` or `await user.clear(field)`,
then `await user.paste('Brake shoe')`. Keep `type` for per-key behavior such as
masks or live search. Scope expensive role/name queries with
`within(row).getByRole(...)`. Measure before changing `pool`, `isolate` or
`deps.optimizer`: changes can break or hang mocked tests.

**Async actions in components.** When a component awaits a callback or request,
control its promise: hold it unresolved to assert the pending state (disabled
button, "Saving…"), resolve it to assert success, and reject it the way the
backend does to assert the error state, the kept input, and the control enabled
again.

**Hooks.** Use `renderHook` with `initialProps` and `rerender` to change
arguments, `result.current` for the latest value, and `unmount` for cleanup.
Wrap state updates triggered outside Testing Library in `act`. Test the hook
through a small component when its promise is about what a user sees.

**Timers and dates.** Use `vi.useFakeTimers()` in `beforeEach` and
`vi.useRealTimers()` in `afterEach`. `vi.setSystemTime()` changes the clock
without firing timers. For React updates, use
`act(() => vi.advanceTimersByTime(ms))` or
`await act(() => vi.advanceTimersByTimeAsync(ms))` when promises run between
timers. Check no effect at `delay - 1`, the effect at `delay`, restart on change
and timer cleanup at unmount (`vi.getTimerCount()`).

With fake timers, use
`userEvent.setup({ advanceTimers: vi.advanceTimersByTime })`. If user-event
still hangs, try `vi.useFakeTimers({ shouldAdvanceTime: true })`; the clock then
advances with real time, so test exact boundaries with explicit timer steps, not
across user-event calls. Date-times without an offset use the runner's time
zone; ISO date-only strings are UTC midnight. Set the clock for the code's
intended zone and include times when local and UTC dates differ.

**Module mocks.** Put `vi.mock(path, factory)` at the top level (Vitest 5
rejects nested calls). Match the path the unit imports. Use `vi.hoisted` for
factory variables and `await vi.importActual(...)` to keep non-mocked exports.
`vi.mocked(fn)` types a mocked import. Use `vi.doMock` with dynamic `import()`
for per-test factories. Pair `vi.stubGlobal` with `vi.unstubAllGlobals()` or use
the project's cleanup.

**Mock state between tests.** Vitest 5 defaults to `clearMocks: true`: call
history clears, implementations stay. `mockReset` resets mock implementations;
`restoreMocks` restores only `vi.spyOn` spies. Set behavior per test or in
`beforeEach`.

**Requests.** Replace `fetch` (or use the project's MSW handlers) and record
each request's method, path, query and body from the `Request`. Drive the real
API client or RTK Query store with its middleware, then assert the exact
requests and what the caller gets back, including the error shape for a failing
status. For RTK Query, test the tags: after a mutation, the affected query is
fetched again. `fetchBaseQuery` looks `fetch` up on every request, so stubbing
after import works; a client that stores `fetch` at import time needs the stub
before it is imported.

**Reducers and selectors.** Get the initial state with
`reducer(undefined, { type: 'init' })`; for each action, assert the exact state
after from a state before, including fields that must not change. Feed selectors
state containing the rows they must leave out.

**happy-dom limits.** No layout (`getBoundingClientRect` returns zeros). CSS
files imported by components are not loaded, so `toBeVisible` sees only inline
styles, `hidden` and `<style>` elements in the document. `matchMedia`,
`ResizeObserver` and `IntersectionObserver` exist without doing what a browser
does. A test that stubs one of these does not exercise the behavior that depends
on it: say so in your report and leave that behavior to an end-to-end test.

**Snapshots.** Use one only for stable serialized output nobody would assert
field by field, and prefer small inline snapshots; assert behavior with explicit
expectations.

## When a test exposes a bug

When writing tests for existing code, keep a test that exposes a bug failing,
leave production code unchanged and finish the other tests. Report the failing
test, input and promised behavior. For an authorized behavior change or fix,
follow [changing code](references/changing-code.md).

## Finish

After the last relevant edit, run the touched test files and affected caller
tests with the project's test command. Check for unexpected failures, unhandled
errors and act warnings. Rerun with `--sequence.shuffle` and run the project's
type check if it covers tests. Separate tests kept failing for a known bug from
unexpected failures; do not report the latter as passing.

Report what you tested, the bugs found with their failing tests, and what the
tests cannot prove (real layout, a real browser API, the real backend).
