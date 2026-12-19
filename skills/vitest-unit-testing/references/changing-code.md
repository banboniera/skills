# Changing code that has tests, and tests that start failing

For an authorized change, finish when tests prove the requested behavior and
affected callers still meet their promises. For investigation only, start at
failure or flake triage below and report without editing.

## Before the change

1. Establish the requested promise and approvals, including any external
   contract change. Find assertions of the old behavior by searching for the
   unit, props, text and values. Identify affected callers, their tests, and
   shared mocks and fixtures. Choose the baseline and final checks for these
   paths before editing any of them.
2. Follow [Find the promise](../SKILL.md#find-the-promise) before the first test
   command. Run the relevant tests on unchanged code and record failures already
   present. Keep that baseline separate from failures introduced during the
   change. Reuse equivalent evidence already obtained for this state; if the
   baseline is blocked, report the gap.

## Test first

Before editing the unit, add or update the tests for the requested behavior. If
a rule is relaxed, test the newly allowed case and the cases still refused. On
unchanged code, observe a failure of the relevant assertion, not of setup,
import or query. If the test fails for the wrong reason, fix the check first. If
it passes, check that it exercises the promise; if the promise already holds,
report it rather than changing the unit to manufacture a difference.

Change the code only after confirming the relevant failure, then rerun the tests
to confirm they pass. An existing failure counts as red if it already shows that
the unit breaks the exact promise the fix must restore.

## Traps when changing code

- **A changed type or payload shape** changes every mock and fixture that builds
  it: update the shared ones once and let the type check find the rest.
- **A changed prop, callback or return value** changes every caller: search for
  the callers, update them, and run their tests.
- **Renamed texts and labels** break queries across tests: search for the old
  text. A test that still passes after a rename may assert an absence that is
  now trivially true.
- **Snapshots:** after establishing red and implementing the authorized change,
  triage the differences. Use `-u` only for tests whose promised output changed.
  Read each new snapshot before keeping it; an update accepts regressions too.
  Verify with a normal run after the update.

## When existing tests fail after the change

Sort every failure into one of three kinds before editing anything:

- **Old promise:** update the affected expectation to the requested behavior and
  preserve the rest of the coverage. If a field becomes optional, assert that a
  blank value is accepted and sent as specified; keep testing the other fields'
  rules.
- **A regression:** the test asserts something the task did not ask to change.
  Fix the code, not the test.
- **A test of implementation details:** it pins an internal call, private state,
  DOM structure or call order the unit never promised. Rewrite it to assert the
  promise instead of re-pinning the new details.

## When a test fails and you did not just change the code

Read the assertion, diff and any DOM printed with a failing query. Use
`git log -p` on the unit, imports, shared mocks and setup, Vitest config and
dependencies to find the change. After an upgrade, read the release notes
between the installed versions before classifying each failure.

Classify the failure using the three kinds above before editing. For
investigation only, report the classification and cause. For a requested fix:

- Intended change: update the test and cite the commit.
- Regression: report the cause and commit, then follow
  [Before the change](#before-the-change) and [Test first](#test-first) to fix
  the code.
- Test of implementation details: rewrite the test to check the unit's promise.

## When a test fails only sometimes

Follow [Find the promise](../SKILL.md#find-the-promise) before reproducing. Do
not add test retries. Compare the file alone, with related tests, and with
`--sequence.shuffle`. Cap repeated runs at ten and report any failure you could
not reproduce rather than claiming a cause or fix.

Apply a fix only when requested.

| Symptom                                                         | Usual cause                                                                                                                           | Fix                                                                                                                    |
| --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| Passes alone, fails in the suite or in another order            | State left behind: a mock implementation, a stubbed global, fake timers, module-level variables, storage, or a render without cleanup | Set mock behavior per test; restore globals and timers in `afterEach`; check the setup file's cleanup                  |
| Fails near midnight, on another machine, or in CI               | The real clock or the machine's time zone                                                                                             | Fake the clock with `vi.setSystemTime`; write dates with offsets; pin `TZ` for the run                                 |
| An assertion sometimes sees the old state                       | A check that runs once before an async update (`getBy...` right after an unawaited action)                                            | Await the interaction; `findBy...` or `waitFor` for what appears later                                                 |
| A test hangs under fake timers                                  | user-event or a promise waiting on an unadvanced timer                                                                                | See [Timers and dates](../SKILL.md#behaviors-and-their-traps); use `advanceTimersByTimeAsync` for promise chains       |
| An "act" warning or an unhandled rejection after the test ended | Work the test started but did not await                                                                                               | Await it, or assert its end state before the test finishes                                                             |
| Times out only with other tests or in CI                        | Workers compete for CPU; long typing or broad role/name queries are common costs                                                      | See **Speed** in [SKILL.md](../SKILL.md#behaviors-and-their-traps). Raise the timeout only for work that cannot shrink |

For investigation only, report and stop. For a code fix, follow
[Before the change](#before-the-change) and [Test first](#test-first); for a
test fix, preserve the promise. Repeat the reproducer after the fix and report
the cause and observed results.

## Report

If you made changes, use [Finish](../SKILL.md#finish) after the last relevant
edit; reuse checks already run on that state.

List the added tests and confirm that each failed before the change. List each
changed expectation and why it changed, affected callers or contracts,
regressions found, and the before-and-after runs.
