---
description: Evaluate skill or harness changes.
argument-hint: "<question, change to measure, or saved run directory>"
---

# Bench

Request: $@

Compare profiles without editing candidates or changing the live setup.
Locate Bench with `realpath "$(realpath skill://harness-review)/../../bench"`.

- **Design:** state the baseline, one change, minimum benefit, controls,
  [limits](../../bench/references/cases.md#decision-criteria) and likely cost.
  Stop before opening held-out cases.
- **Saved run:** [interpret](../../bench/references/trials.md#interpret)
  without rerunning or regrading.
- **Real work:** [compare authorized measurements](../../bench/references/trials.md#validate-against-real-work)
  with the saved report. Don't collect sessions.

## New comparisons

Define the decision and the action that would settle it. Loading a skill
doesn't prove it worked. If isolation prevents the action, stop and propose
a safe test.

Follow the [trial procedure](../../bench/references/trials.md):

- **Inspect:** check profiles, feasibility and graders offline. Stop there.
- **Explore:** test a [sanitized case](../../bench/references/cases.md#development-cases),
  a different task requiring the same judgment, a near miss and ordinary work.
  [Calibrate](../../bench/references/trials.md#calibrate-development-only)
  before costly runs. A/A measures noise, not improvement.
- **Confirm:** for shared defaults, consequential changes or improvement
  claims, freeze the experiment before creating or opening independent cases.
  Label candidate-only freezes as legacy.

Get separate approvals for paid authors, the exact run receipt and budgets,
and paid grading. Quotes and past approvals don't count.

## Report

Lead with the recommendation and its scope. Separate measured effects from
adoption criteria. Include the change, model, family wins and losses,
safeguards, selection, cost, time and gaps. Link the run and report.

Don't generalize target results to everyday work or count simulated replies
as human rework. Give the next decisive check or rollback condition.
The user decides.
