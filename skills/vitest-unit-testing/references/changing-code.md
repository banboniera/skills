# Changing code that has tests, and tests that start failing

## Before the change

Run the unit's tests and keep the result, so failures already there are not blamed on your change. Find everything that depends on the behavior you will change: tests that assert it (search for the function, component, prop and text names and the values involved), the unit's callers and their tests, and shared mocks or fixtures that encode the old shape.

## Test first

Before any edit to the code, however small, write or update each test to the new promise and run it to see it fail on the assertion about the behavior, not on an import error, a query typo or a missing mock. Then change the code and see it pass. When a rule is relaxed, test that the newly allowed case works and that the cases still refused are refused.

## Traps when changing code

- **A changed type or payload shape** changes every mock and fixture that builds it: update the shared ones once and let the type check find the rest.
- **A changed prop, callback or return value** changes every caller: search for the callers, update them, and run their tests.
- **Renamed texts and labels** break queries across tests: search for the old text. A test that still passes after a rename may assert an absence that is now trivially true.
- **Snapshots:** update with `-u` only for the tests the change affects, and read each new snapshot before keeping it; an update accepts regressions too.

## When existing tests fail after the change

Sort every failure into one of three kinds before editing anything:

- **The old promise:** the test asserts exactly the behavior the task changes. Update it to the new promise in the same change, keeping everything else it covered: when a field becomes optional, the test that expected the error now expects the blank value to be accepted and sent as the new promise says, while the other fields' rules keep their tests. Never delete it or loosen it to "renders" or "was called".
- **A regression:** the test asserts something the task did not ask to change. Fix the code, not the test.
- **A test of implementation details:** it pins an internal call, private state, DOM structure or call order the unit never promised. Rewrite it to assert the promise instead of re-pinning the new details.

Change a test's expectation only when you can tie it to the requested change. List every test whose expectation changed and why.

## When a test fails and you did not just change the code

Read the failure: the assertion, the diff, and for a query error the DOM Testing Library prints. Find what changed since the test last passed: `git log -p` on the unit, the modules it imports, the shared mocks and setup file, the Vitest config, and the dependencies. Sort the failure into the same three kinds. An intended change: update the test and cite the commit. A regression: report it with the commit that caused it, and fix it only if the user asked for a fix. A test of implementation details: rewrite it to its promise.

After an upgrade, read the release notes between the two versions and decide for each failing test whether the code or the test is affected. For example: Vitest 5 clears mock call history before every test by default and throws on `vi.mock` inside a function; Vitest 4's `vi.restoreAllMocks()` restores only `vi.spyOn` spies; Vitest 3 fakes every available timer API by default, `performance.now()` included; React 19's `act` returns a promise to await for async work.

## When a test fails only sometimes

Find the cause instead of adding a retry. Reproduce it: run the file alone, in the full suite, with `--sequence.shuffle`, and repeatedly.

| Symptom | Usual cause | Fix |
| --- | --- | --- |
| Passes alone, fails in the suite or in another order | State left behind: a mock implementation, a stubbed global, fake timers, module-level variables, storage, or a render without cleanup | Set mock behavior per test; restore globals and timers in `afterEach`; check the setup file's cleanup |
| Fails near midnight, on another machine, or in CI | The real clock or the machine's time zone | Fake the clock with `vi.setSystemTime`; write dates with offsets; pin `TZ` for the run |
| An assertion sometimes sees the old state | A check that runs once before an async update (`getBy...` right after an unawaited action) | Await the interaction; `findBy...` or `waitFor` for what appears later |
| A test hangs under fake timers | user-event or a promise waiting on a timer nobody advances | `vi.useFakeTimers({ shouldAdvanceTime: true })` with `userEvent.setup({ advanceTimers: vi.advanceTimersByTime })`; `advanceTimersByTimeAsync` for promise chains |
| An "act" warning or an unhandled rejection after the test ended | Work the test started but did not await | Await it, or assert its end state before the test finishes |
| Times out only in the full suite or in CI | Too much work for the default 5 s once workers compete for CPU, usually `user.type` of long values or many `getByRole` name queries | Paste values that need no per-key behavior and scope queries with `within` (SKILL.md, "Speed"); raise the timeout only for work that cannot shrink |

Prove the fix by running the test repeatedly, and report the cause, not just the change.

## Report

List the tests you added and confirm each failed before the change, the tests whose expectations changed with the reason for each, any caller or contract the change affects, any regressions found, and the runs before and after.
