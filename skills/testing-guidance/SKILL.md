---
name: testing-guidance
description: Use to measure an omp skill, rule or command with trial runs, trigger tests or a benchmark.
---

# Testing guidance

The goal is a verdict backed by runs: does this guidance make agents do the
right thing more often than without it, break nothing that worked, and load
when it should, for no more money than the user approved. Each eval request
runs as a headless omp session in a throwaway copy of its fixture, once per
rep in each arm: `without` (the target removed), `with` (the working copy) or
`old=<git-rev>`.

```sh
T="$(realpath skill://testing-guidance/scripts/trial.py)"   # --help lists subcommands and flags
R="$(realpath skill://testing-guidance/scripts/report.py)"
```

1. **Eval set.** Write or extend `evals/<target-name>/evals.json` per
   [evals.md](evals.md): controls, routine work, challenges from past
   failures and boundary pairs in its composition counts, plus trigger
   queries for a listed skill or a description-only rule. Compare every
   criterion with the intended behavior (Agreement in
   [evals.md](evals.md#criteria)). Write the goal as counts the benchmark
   reports, for example "gates pass; `with` passes ≥ 80% of routine runs and
   is better than the comparator on 2 more held-out challenges than it is
   worse; on test, 4/4 should-load queries load and 4/4 near misses stay
   unloaded".
2. **Validate, then dry-run, free.** For a skill, run `hint` and report the
   description's length, the listing text the model gets and whether it is
   verbatim, compressed, a preview or hidden; for a triggered rule, run
   `rules`. Then run `run --dry-run --budget 0 --split all` on the planned
   arms and, with trigger queries, `triggers --dry-run --budget 0 --split
   all`, each into its own fresh `--out`. Each prints `dry run ok: …` once
   every run passed isolation. Fix every refusal and isolation error, and
   close or name each composition gap they print, before a paid pilot.
3. **Approval.** New guidance runs `without` and `with`; changed guidance runs
   `old=HEAD` and `with`, plus `without` when the question is whether it is
   needed at all. A renamed or merged target runs its predecessor as
   `old=HEAD:<repo-relative path>`, installed under the new name. The first of
   these arms is the comparator from here on.
   Count every session: the pilot, each train iteration (train evals × arms
   × reps, plus train queries × reps) and the held-out comparison (test
   evals × 2 arms × reps, plus test queries × reps for each arm that has the
   target: `with` alone for new guidance), and estimate the grading calls,
   which run outside the ledger. Ask the user to approve, in one question:
   the eval prompts and criteria, the goal, one `provider/id` model passed
   as `--model` to every run and trigger test, the number of iterations
   (default 3) and one total budget. The approved set and goal stay fixed
   (Agreement in [evals.md](evals.md#criteria)). Wording micro-tests
   ([micro-tests.md](micro-tests.md)) cost cents and need the same approval.
4. **Pilot, then run.** Start with `run --limit 1 --reps 1` and compare its
   cost per session with your estimate; its gates cover that one case only.
   If the plan still fits, run in the background with `--budget <approved
   total>`; otherwise ask again. Every invocation gets a fresh `--out`
   directly under one directory outside the guarded trees. Invocations there
   share its `spend.jsonl`, a second paid invocation is refused while one
   runs, and `run` and `triggers` refuse an `--out` that holds earlier
   output. After another approval, pass the old total plus the new amount.

   ```sh
   cache="${XDG_CACHE_HOME:-$HOME/.cache}/omp-trials/<name>"   # one ledger: $cache/spend.jsonl
   python3 "$T" run --target <path> --evals <evals.json> --model <provider/id> \
     --out "$cache/iteration-<N>-run" --split train --budget <USD> \
     --arm old=<shipped-rev> --arm with   # new guidance: --arm without --arm with
   python3 "$T" triggers --target <path> --evals <evals.json> --model <provider/id> \
     --out "$cache/iteration-<N>-triggers" --split train --budget <USD>
   ```

   A run exits 1 when the budget leaves a planned run unstarted (a run waits
   while others hold reservations), an arm loads the wrong copy, or a file outside the trial
   changes; fix the cause before rerunning.
   Wait for a run to finish before editing the target, its eval set or
   fixtures: a guarded change stops the runs not yet started, and finished
   runs stay charged.
5. **Grade** in a Python eval cell (judge calls, a few cents, outside the
   ledger), then aggregate with `python3 "$R" <run --out> [--previous <earlier
   run --out>]`. The judge sees check results, so first read failed checks
   against their output and the run's `diff.patch`, starting with those
   failing in every arm. Fix only a check that mis-scores the approved
   behavior, rerun it on the saved changes of every arm with `python3 "$T"
   recheck <run --out> --evals <evals.json>`, and grade once the replay
   succeeds:

   ```python
   from pathlib import Path
   exec(read("skill://testing-guidance/scripts/grade.py"))
   await grade(Path("<run --out>"), judge_batch, completion)
   ```

6. **Analyze** every flag in `benchmark.md` against the runs:
   - `Gates: fail`: a control or boundary case failed a `with` run
     (`unstable`: the shipped version fails it too). Read those transcripts.
     A failure the guidance caused blocks the candidate. A check fault gets
     step 5's recheck. A fixture or session fault gets fixed, and that eval
     runs again with `--eval <id>` on its split into a fresh `--out`; report
     both. A failure none of these explains still blocks: rerunning until it
     passes hides it.
   - `Gates: incomplete` and "Evidence incomplete in": a run was skipped,
     ungraded or partly graded, a check could not decide, the session
     exited nonzero with no failed criterion, or the models differ; the case
     table gives the reason for every arm. Complete the evidence; incomplete
     never counts as a pass, and the report compares only complete arms on
     one model.
   - "Subset: N of M cases": the gates and counts cover only the selected
     cases.
   - `worse in with than <comparator>` on a case or criterion: read both
     arms' runs before calling it a regression; three reps show only large
     drops.
   - "Loaded in with" below every run on a case meant to load the guidance:
     fix the trigger first; content results mean little until it loads.
   - A trigger miss prints the skills loaded in order. A near miss that
     loads the target only after a skill linking to it still counts as a
     miss; say in the report which skill routed there.
   - `without` touched the target's files: the baseline leaked; rerun with
     `--hide-references` or read those runs as contaminated.
   - The categories table counts cases where `with` is better, the same or
     worse than the comparator. No gain on routine and challenge cases is no
     evidence for the change: the guidance is a no-op there, or the evals
     miss its failure. A gain on a few held-out cases is directional, not
     proof; say so.
   - "same in with and <comparator>", "never passes", "varies within an
     arm": the criterion does not separate the arms, has not passed in any
     run, or needs more reps.
   - Iterations are compared only on the same plan (cases, prompts,
     fixtures, criteria), complete runs and one observed model; the report
     withholds the change otherwise.
   - `eval_feedback.json` lists weak and missing expectations; changing them
     is a criterion change.
   - Read the transcripts (`session/*.jsonl`) of failing and costly runs for
     steps the guidance wastes; code every run rewrote belongs in `scripts/`.
7. **Iterate or stop.** When the request is to check or measure, run the
   approved splits, report, and change nothing: the report proposes the
   changes. When it is to improve the guidance, stop iterating once the goal
   is met, the approved iterations have run, the last change did not raise
   the goal metric, or the budget left covers only the held-out comparison;
   otherwise change the guidance per
   [writing-guidance](skill://writing-guidance), generalizing from the
   failures instead of fitting the prompts, and run the next iteration from
   step 4. Then compare the candidate with the comparator once on `--split
   test`: `run` with both arms into `$cache/test-<K>-run`, and `triggers`
   once per arm that has the target into `$cache/test-<K>-triggers-<arm>`,
   with a new K for every attempt. Keep the shipped version (or, for new
   guidance, add nothing) unless the candidate passes every gate, every
   held-out query is conclusive, and it meets the goal against the
   comparator; once that comparison has decided, mark the test split spent
   (Split in [evals.md](evals.md#evals)). When the budget cannot cover it,
   report "held out not measured". For a scripted metric,
   [loop.md](loop.md) runs the train loop unattended.

## Report

The verdict first: gates, goal met or not, on which model, how the arms
differ (loaded, pass rates by category, cases better or worse than the
comparator, trigger sides as counts), the money spent of the budget, and why
the iterations stopped. Then the benchmark table, each flag with its
explanation, composition gaps left open, criteria found to disagree with the
approved behavior and what was decided, the changes per iteration, what
stays unmeasured (rule judges, outputs only a person can judge, other
models), and the path to `report.html`.
