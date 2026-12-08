---
name: testing-guidance
description: Use to measure an omp skill, rule, command or context file with trials, trigger tests or benchmarks.
---

# Testing guidance

Goal: a verdict backed by runs, within the budget the user approved: the
guidance makes agents act right more often than the comparator, breaks nothing
that worked, loads when it should, and wins on held-out cases from authors who
never saw it.

If the sandbox cannot start, ask the user; only they decide on
`--no-sandbox`.

Eval files ([evals.md](evals.md), [Layout](evals.md#layout) for where every
file goes): the **dev set** `.omp/evals/<name>/evals.json`, which you write
and iterate on, and **held-out batches**
`.omp/evals/<name>/heldout-<K>/evals.json`, which other authors write after
the candidate is frozen and which decide once. Never write, pick or brief
from a held-out case: an author who knows the candidate writes cases it passes.

```sh
T="$(realpath skill://testing-guidance/scripts/trial.py)"
R="$(realpath skill://testing-guidance/scripts/report.py)"
```

For a context file (`AGENTS.md`, `CLAUDE.md`, `.omp/RULES.md`, `WATCHDOG.md`),
pass `--target` relative to the eval's `fixture` or `repo`, or an absolute
source path if more than one matches. Each arm installs its copy at that path
after `setup`, and `without` removes the file. Omit trigger queries. The dry
run checks installation, not prompt delivery; `WATCHDOG.md` is dry-run only
because trials disable advisors.

1. **Dev set.** Write or extend it per [evals.md](evals.md): its composition
   counts, trigger queries for a listed skill or description-only rule, and
   every criterion checked against the approved behavior
   ([Agreement](evals.md#criteria)). State the goal as counts the benchmark
   reports, e.g. "gates pass; `with` passes ≥ 80% of routine dev runs; on the
   held-out batch `with` beats the comparator on 2 more cases than it loses;
   4/4 should-load queries load and 4/4 near misses do not".
2. **Validate and dry-run, free.** For a skill, run `hint` and report the
   description's length and whether the model gets it verbatim, compressed,
   as a preview or not at all; for a triggered rule, run `rules`. Read every
   `setup`: the dry run executes it. Run `run --dry-run` on the planned arms
   into a fresh `--out` (it checks the trigger queries too) until it prints
   `dry run ok: …`. Fix every refusal; close or name each composition gap.
3. **Approve.** Before the first edit, record the shipped revision
   (`git rev-parse HEAD`, `<rev>` below). Arms, comparator first:
   - new guidance: `without`, `with`;
   - changed guidance: `old=<rev>`, `with`, plus `without` when the question
     is whether it is needed;
   - a renamed or merged target: `old=<rev>:<repo-relative path>` of its
     predecessor, `with`.

   To improve guidance, the first paid run measures the comparator (and
   `without`) before any candidate exists; if `without` already meets the
   goal, propose deleting the target.
   Estimate the sessions (pilot; that first run; per iteration, dev evals ×
   arms × reps plus queries × reps per arm with the target; the held-out
   authors; the held-out run, batch evals × 2 arms × reps plus its queries),
   the grading calls (outside the approved budget) and the wall-clock time at
   8 sessions in flight. Print the plan with `approve` without `--answer`:
   pass it the access and cap options the runs will use (`--no-sandbox`,
   `--sandbox-ro`, `--hide-references`, `--max-cost`); it shows what the plan
   pins and a `Receipt:`. Paste the plan into one `ask`, and ask for: the
   goal, one `provider/id` model, reps, iterations (default 3), one total
   budget, the time. Record the reply with the preview's receipt:

   ```sh
   python3 "$T" approve --evals <evals.json> --target <path> --model <provider/id> \
     --arm <comparator> --arm with --reps 3 --iterations 3 --budget <USD> \
     --goal "<the goal>" --receipt <receipt> --answer "<the user's reply, quoted>"
   ```

   It prints `approved: plan <id>`; every paid `run` and `triggers` under
   this approval passes `--plan <id>` and spends from that plan's one
   budget. A run may narrow the plan (fewer arms, cases, reps; less access),
   never widen it, and `old=<rev>` arms install the commit pinned at
   approval. `trial.py ledger --evals <evals.json>` shows each plan, its
   answer and the budget settled, reserved and left.

   - Only the user's reply to this plan approves: ask again for each plan
     and held-out batch; an earlier or general answer approves nothing, and
     a newer approval of an eval file supersedes its older plans.
     "Cost doesn't matter" lifts a ceiling; it approves no case, criterion,
     goal or model. Never offer an option that delegates the approval, and
     never tell a subagent its cases count as approved.
   - `--budget` is the expected spend plus the in-flight margin `approve`
     prints: every session in flight reserves its whole cap, and no session
     starts on less.
   - Any change after a result (cases, expectations, checks, fixtures,
     `setup`, reps, goal) is a new plan: show it, approve again, run both arms
     again; never pool results from before and after. A fixed check replays
     free with `recheck` (step 5).
   - Wording micro-tests ([micro-tests.md](micro-tests.md)) need the same
     approval.
4. **Pilot, then run.** Once per plan, before its first paid run, run `run
   --limit 1 --reps 1` and compare its cost and time per session with the
   estimate; if a session costs far more (a whole repository, a build), make
   the fixture smaller first. Then start `run` as a background `bash` job
   with `notify: "^Cases done"`, into a fresh `--out`; one `run` runs the
   cases and probes the trigger queries under every arm with the target:

   ```sh
   cache="${XDG_CACHE_HOME:-$HOME/.cache}/omp-trials/<name>"
   python3 "$T" run --target <path> --evals <evals.json> --model <provider/id> \
     --plan <id> --out "$cache/iteration-<N>-run" \
     --arm old=<rev> --arm with   # new guidance: --arm without --arm with
   ```

   - Exit 1: the budget left a run unstarted, an arm loaded the wrong copy,
     or an input of later runs changed. Fix the cause, then, within the
     approval, rerun the affected cases with `--eval <id>` and unfinished
     probes with `triggers --arm <arm>`, each into a fresh `--out`; until
     then that evidence is incomplete. On a held-out batch, report the gap
     and ask the user before any rerun.
   - Never pipe a paid command into `tail` or `head`, and chain paid
     commands only with `&&`: a pipe hides the exit status and the next
     command spends anyway.
   - Arms are frozen at the start. Leave the eval file's directory, its
     fixtures and `scripts/` alone while a run goes: a change stops the runs
     not yet started. With `--no-sandbox` any change in the target's
     repository stops them; run from your own `git worktree` when another
     session edits it (`agent://peers`, `git status`).
   - A change to `scripts/` mid-evaluation is its own change, with tests;
     never compare runs on the old harness with runs on the new.
   - Take a blocked operation (a credential file, the guard) to the user;
     rewording the command around it is not a fix.
5. **Grade** at `run`'s `Cases done` line (its probes may still be running),
   or once it exits, in a Python eval cell; aggregate after it exits with
   `python3 "$R" <run --out> [--previous <earlier run --out>]`. First read
   failed checks against their output and `diff.patch`, starting with those
   failing in every arm; fix only a check that mis-scores the approved
   behavior, replay it once `run` exits with
   `python3 "$T" recheck <run --out> --evals <evals.json>`, then grade. Set
   `second` to a model role of another vendor than `--model` (`@council-sol`
   for an Anthropic model). With no such role, leave `second` out: uncertain
   verdicts stay unadjudicated and their runs incomplete; report that.

   ```python
   from pathlib import Path
   exec(read("skill://testing-guidance/scripts/grade.py"))
   await grade(Path("<run --out>"), judge_batch, completion, second="@council-sol")
   ```

   A case passed only when the report says so, not when its checks pass.
6. **Analyze** every flag in `benchmark.md` against the runs:
   - `Gates: fail`: read the failing transcripts. A failure the guidance
     caused blocks the candidate; a check fault gets step 5's recheck; a
     fixture or session fault is a new plan. A failure none of these explains
     still blocks; never rerun until it passes.
   - `Gates: incomplete` or "Evidence incomplete in": complete the evidence;
     incomplete never counts as a pass.
   - `worse in with than <comparator>`: read both arms' runs before calling
     it a regression; three reps show only large drops.
   - "Loaded in with" below every run on a case meant to load the guidance:
     fix the trigger first; content results mean little until it loads.
   - A near miss that loads the target only through a skill linking to it is
     still a miss.
   - `without` touched the target's files: the baseline leaked; rerun with
     `--hide-references` or treat those runs as contaminated.
   - Categories: no gain on routine and challenge cases is no evidence for
     the change; a gain on a few held-out cases is directional, not proof.
   - "same in with and <comparator>", "never passes", "varies within an
     arm": the criterion does not separate the arms, has never passed, or
     needs more reps.
   - Compare iterations only on the same approval, complete runs and one
     model: `trial.py history --plan <id>` shows each invocation's passes
     per case and arm, never pooled across invocations.
   - `eval_feedback.json` lists weak and missing expectations; changing one
     is a new plan.
   - Read the transcripts (`session/*.jsonl`) of failing and costly runs for
     steps the guidance wastes; code every run rewrote belongs in `scripts/`.
7. **Iterate to the goal** on the dev set. A check-or-measure request runs
   the approved files, reports and changes nothing. To improve, make one
   change per iteration per [writing-guidance](skill://writing-guidance),
   answering a failure seen in two cases or a real incident (a line that
   paraphrases one case's fixture fits only that case), then `run` again
   into a fresh `--out`, without the pilot.
   Stop at the first of: goal met (go to step 8; never polish past it),
   approved iterations spent, a change that did not raise the goal metric
   (revert it), budget left covering only step 8. Never rerun an unchanged
   target on an unchanged approved file; its results stand.
8. **Held-out decision**, for every change you keep. Steps 2–4 need no
   candidate: start them once step 3 is approved, while the dev set iterates,
   when the intended behavior and scope are settled; a later change of scope
   discards the drafts.
   1. **Freeze** the candidate: commit it or record its tree id; change it
      again only after the decision.
   2. **Base:** `git worktree add --detach "$cache/heldout-<K>-base" <rev>`,
      a checkout without the candidate (for new guidance, the revision
      before the target existed).
   3. **Brief:** the intended behavior in the user's words, real incidents
      (`origin`s, archive sessions) not in the dev set, the base worktree's
      path, the batch counts in [evals.md](evals.md#composition), the eval
      format and its [Layout](evals.md#layout): fixtures as small trees under
      `fixtures/`, the repository's guidance and stand-ins only through
      `"project_guidance"` and `"stand_ins"`. Leave out the candidate, its
      diff, the dev cases, every run result and your notes on failures.
   4. **Draft:** one `task` call, the brief as `context`, one item per
      author: the council members the task tool lists (`council-opus`,
      `council-sol`, `council-astra`, `council-neon`) minus the one whose
      model is `--model`; with no council, two default `task` agents. Each
      reads only the base worktree and the brief's sources, writes only into
      `$cache/heldout-<K>-drafts/<author>/`, and drafts one case per category
      (a boundary case as a stop/proceed pair) with fixture, checks,
      expectations and its `author`, plus two should-load queries and two
      near misses when the target is listed. Each ends with only the drafts'
      path; read no draft or author transcript before the freeze. Respawn a
      failed author once. Drop a draft whose transcript (`history://<id>`)
      shows reads of the candidate.
   5. **Curate** into `.omp/evals/<name>/heldout-<K>/evals.json` without rewording
      toward the candidate. Keep one family per incident, both sides of a
      boundary pair included. Drop a case that scores a feature only the
      candidate has (its file format, flag or command); take one that
      contradicts the approved behavior to the user. Prove each check on two
      results you make by hand: the approved behavior passes it, a plausible
      wrong one fails it. Read every `setup`. Then register it once:
      `python3 "$T" register --evals <batch evals.json>` writes its `batch`
      id; commit the batch with it.
   6. **Approve** the batch as in step 3, with `--iterations 1`.
   7. **Run once:** `run` with the comparator and the frozen candidate into
      `$cache/heldout-<K>-run`; it probes the queries under each arm with
      the target. Its first paid admission binds the batch to the candidate
      and its first session takes the batch's one full run, both in
      `trials.db`; `trial.py` refuses another candidate and a second full
      run. A batch this database does not know (it was lost, or this is
      another machine) is refused: retire it and write a fresh batch. A
      check fixed after this run is reported with both results, and keeping
      the candidate then is the user's call.
   8. **Decide:** keep the shipped version (for new guidance, add nothing)
      unless the candidate passes every gate, every held-out query is
      conclusive, and it meets the goal against the comparator; keeping it
      otherwise is the user's call. Set `"spent": true`: the batch is
      regression evidence from then on, and a changed candidate needs a fresh
      batch. Remove the base worktree.

   Wording micro-tests, check-or-measure requests and regression cases from
   a real incident with a scripted check need no batch; the report says "no
   held-out decision", or "held out not measured" when the budget cannot
   cover it.

## Report

1. The verdict: `benchmark.md`'s Gates line quoted verbatim; goal met or
   not, on which model; the held-out batch, its authors' models and whether
   they were independent; how the arms differ (loaded, pass rates by
   category, cases better or worse than the comparator, trigger sides as
   counts); money and time spent of the budget; why the iterations stopped.
   An approved behavior no run measured makes the verdict "not done:
   untested <behavior>".
2. The benchmark table and each flag with its explanation.
3. Open composition gaps; criteria that disagreed with the approved behavior
   and what was decided.
4. The changes per iteration.
5. What stays unmeasured (rule judges, outputs only a person can judge, other
   models).
6. The path to `report.html`.
