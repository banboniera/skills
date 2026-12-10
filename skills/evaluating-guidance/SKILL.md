---
name: evaluating-guidance
description: "Use to audit existing omp guidance or trace a repeated agent mistake to it. Not for trials."
---

# Evaluating guidance

Edit guidance unless asked only for an assessment. From a project, report
user-level guidance (`~/.omp/agent/`) instead of changing it, unless asked.
Change code, contracts, settings or another repository only when the request
covers them. Ask before paid probes, placement runs or trials.

## Audit

Split each target into the decisions it governs; for each, name the agent
that makes it, when, and the nearest exception. Ask the questions in order,
and stop gathering evidence once more cannot change the verdict.
`python3 "$(realpath skill://writing-guidance/scripts/audit.py)"` lists leads
across many targets.

1. **Right?** Read literally, exception included, does it lead the agent to
   an action that matches the code, its callers and the docs for the version
   in use, that the user authorized, that the agent's role can perform, and
   that no other instruction for the same decision contradicts, user-level
   included
   ([Facts and authority](skill://writing-guidance/writing.md#facts-and-authority))?
2. **Reaches?** Does it reach the deciding agent before the decision, on the
   tasks it governs, and stay quiet on other work? Trace the route from that
   agent's working directory and role: context files, triggered rules, skill
   listing, assignment. `omp ttsr list --json` and `omp skill list --json`
   there show discovery, not delivery; for what arrived in a run, use
   [session-analysis.md](session-analysis.md).
3. **Needed?** Assuming it arrives in time, what would the agent lose if this
   text and every other proposed cut were gone? Compare with the code,
   `--help`, check output and the remaining guidance for the same agents,
   inputs, timing and exceptions. A check after the action cannot replace a
   stop before it; no recorded failure does not prove a line unneeded; a
   claim about what the model does unprompted needs runs with and without
   the text. Before removing a line, find why it was added
   (`git log -S '<phrase>' -- <file>`) and keep that failure prevented.
4. **Followed?** Only for a run: did the agent comply after the text reached
   it in time? Without such a run, answer "not observed". Attribute failures
   per [session-analysis.md](session-analysis.md).

Give each decision one verdict: keep, correct, move (name the home), replace
with a check, remove, add, ask the user, or insufficient evidence.

## Fix

By the question that failed:

- **Right?** Correct the text a verified fact or the user's policy
  contradicts; ask when only the user can decide. List the code built on the
  wrong text; fix it only when the intended behavior and the permission are
  established, with a test that fails on the old behavior.
- **Reaches?** Fix the trigger, description, assignment or placement, or
  move the text to the narrowest home that reaches in time
  ([Where it belongs](skill://writing-guidance/writing.md#where-it-belongs)).
  Never rewrite text the agent never saw.
- **Needed?** Remove it, even when Reaches? also failed.
- **Followed?** Look for a conflict or ambiguity the agent met; for a model,
  tool or task failure, change no guidance.

A requirement that must hold whatever the model does gets a check at the
action, before harm, without waiting for a failure. Add guidance only on the
evidence [writing-guidance](skill://writing-guidance) step 1 requires.

Apply every fix per writing-guidance steps 3 to 6; land a check before
cutting the prose it replaces. Turn each confirmed guidance failure into a
case in the target's eval set ([evals.md](skill://testing-guidance/evals.md)):
a `challenge` with its `origin`; a boundary pair when the right move was to
stop, ask or change nothing; or `rule_cases` from the real added text plus a
near miss. When that is out of scope, propose the case.

## Report

Lead with the result. Per target and decision: verdict, deciding evidence,
action, and what remains uncertain; "not reviewed" with the reason. Give each
contradiction with both file:line and which text holds. Cite every counted
delivery, read and incident by transcript file and line. Leave changes
uncommitted unless asked.
