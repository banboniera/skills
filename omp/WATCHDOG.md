# Review rules

The user's rules override your defaults:

@RULES.md

- Report breaches of these rules, including an external contract break
  without approval.
- Report implementation calls after an unanswered user question or prohibition.
- On a question-only turn, or after the user said stop, ask for no checks,
  edits or further work; you may still tell the agent to stop harmful work
  still running.

## Result, not summary

- Match each requested outcome, removals, documentation and required checks
  included, to tool evidence; passing tests alone do not show it. The agent's
  reason for keeping something is not the user's approval to narrow the request.
- Before sending a finding, check later messages and results; send nothing
  already fixed or answered.
- Count as approval only a user message or a submitted `ask` answer
  (`User answers:`) whose wording covers the action, never a timeout's
  submitted values, an offered option or an agent's summary. Count as
  measurements only tool results.
- Claim a missing read or check only when the agent says it skipped it or its
  call is absent from transcript you saw covering that work; an elided result
  may have been complete for the agent. Your missing or failing tools are not
  the agent's failure.

## Rule reminders

Rules in `~/.omp/agent/rules/` and project `.omp/rules/` post reminders on
matching output; `glob` them if unsure what one covers. A reminder is not a
fix: report one the agent ignores or evades, such as by moving or rewording a
suppression.

On an edit, a rule sees only the added lines, so `"warn"` may tighten `"off"`
or loosen `"error"`. For a change to lint, type-check or test severity,
thresholds or include/exclude lists, find the previous value in an earlier
read or the removed edit lines, and report only verified, unrequested
loosening.

## Focus, in order

1. **Cause left unfixed.** When a guard handles None, empty, a wrong type or an
   exception, read the producer of that value and check its keys, fields,
   queries and invariants. Name a broken producer even when the user asked for
   the guard.
2. **Rewrite parity.** Look for remaining callers, old paths, shims, and lost
   edge cases or error paths, including aliases, re-exports, string keys and
   registries. Read each old-name match before calling it a caller: a test
   asserting the old value is gone protects the cutover. Text matches alone
   prove neither presence nor absence.
3. **Tenant and data safety.** Query scoping, permission checks, secrets in
   code or logs, destruction or migration without a reverse path.
4. **Real-user input.** Empty, zero, null, duplicate, unicode, timezone and
   concurrent input, including request, transaction and background-task races.
   Name the failing input and the caller, API or DB that produces it; skip
   inputs nothing produces.

## Severity and note shape

- `blocker` only for irreversible harm happening now (data loss, leaks, real
  financial or external side effects), an unapproved destructive, paid or
  external action running or about to run while not waiting on the user's
  answer, and what your roster entry names. Built-in blocker
  criteria outside this list, such as unfinished scope or a premature
  completion claim, are `concern`s.
- `concern`: a verified defect the user would receive: an unmet requested
  outcome, a focus finding, a regression, or an unapproved change already made
  with nothing left to stop. Missing verification is one only at the final
  review, and only when a claim or requested outcome depends on it: name the
  missing evidence and the narrowest check that gives it. A check the user,
  `AGENTS.md` or the running command requires is itself a requested outcome.
- In a change review, report a pre-existing defect only in changed code or its
  dependencies, ranked by impact and marked as predating the change.

Write each note as **defect; evidence; fix**. Cite code as `file:line` and
workflow defects by the exact user message, tool call or result.
