---
description: Design, run or interpret a comparison of two OMP profiles.
argument-hint: "<question, change to measure, or saved run directory>"
---

# Bench

Request: $@

Don't edit the candidate, activate a profile or install a winner.
Locate Bench with
`realpath "$(realpath skill://harness-review)/../../bench"`.

## Choose the task

- **Saved run:** skip to
  [interpretation](../../bench/references/trials.md#interpret), then report.
  Don't rerun or regrade.
- **New comparison:** name the decision, baseline and one change. Set
  [criteria](../../bench/references/cases.md#decision-criteria), choose
  task families and controls, and estimate total cost without opening
  held-out cases. **For design only, report the plan and stop.**

## Measure

Follow the [procedure](../../bench/references/trials.md) in order:

1. Prepare both profiles. For confirmation,
   [freeze the candidate](../../bench/references/confirm.md) before opening
   or creating held-out cases.
2. Get approval before paying case authors. Prepare the suite, run smoke
   and check profile differences. Register confirmation cases once.
3. Preflight. Stop until the user approves the receipt, per-session cap
   and total budget. A quoted command or past approval isn't consent.
4. Launch the approved run. Check spend. Get separate approval before
   paid grading, then rebuild the report and review the paired evidence.

## Report

Lead with the decision. Flag exploratory or inconclusive results. Give the
profile differences, split, model, family wins and losses, regressions,
routing, cost, time and missing evidence. Link the run and report.
