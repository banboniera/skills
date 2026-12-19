---
description: Evaluate skill or harness changes.
argument-hint: "{<question> | <change> | <run-dir>}"
---

# Bench

Request: $@

Don't edit candidates or change the live setup.
Locate Bench with `realpath "$(realpath skill://harness-review)/../../bench"`.

## Design and existing evidence

- **Design:** state the baseline, one change, minimum benefit, controls,
  [limits](../../bench/references/cases.md#decision-criteria) and likely cost.
  Stop before opening held-out cases.
- **Saved run:** [interpret](../../bench/references/trials.md#interpret)
  without rerunning or regrading.
- **Real work:** [compare](../../bench/references/trials.md#validate-against-real-work)
  only separately authorized, de-identified measurements with the saved
  report. Don't collect sessions.

## New comparisons

Define the decision and the action that would settle it. Loading a skill
doesn't prove it worked. If isolation prevents the action, stop and propose
a safe test.

Get separate approvals for paid case authors, each run (exact receipt
and budgets) and paid grading. Quotes and past approvals don't count.

Use confirmation for shared defaults, consequential changes or improvement
claims. **Freeze the experiment before creating or opening confirmation
cases**, even for offline inspection. A candidate-only freeze doesn't qualify.

Use isolated profiles. Follow the [trial procedure](../../bench/references/trials.md)
for the requested mode:

- **Inspect:** check profiles, feasibility and graders offline. Stop there.
- **Explore:** test a [sanitized case](../../bench/references/cases.md#development-cases),
  a different task requiring the same judgment, a near miss and ordinary work.
  [Calibrate](../../bench/references/trials.md#calibrate-development-only)
  before costly runs. A/A measures noise, not improvement.
- **Confirm:** compare profiles on independent cases under the frozen design.

## Report

Lead with the recommendation and its scope. Separate measured effects from
adoption criteria. Include the change, model, family wins and losses,
safeguards, selection, cost, time and gaps. Link the run and report.

Don't generalize target results to everyday work or count simulated replies
as human rework. Give the next decisive check or rollback condition.
The user decides.
