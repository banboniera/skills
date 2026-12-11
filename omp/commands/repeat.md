---
description: Repeat a workflow with fresh subagents until a fully covered round keeps nothing or only insignificant changes, or a round cap.
argument-hint: "[--max N] [/command args… | task]"
---

# Repeat

Use fresh reviewers until a fully covered round keeps nothing or only
insignificant changes, or the round cap is reached.

Arguments: {{ args | tojson }}

## Target

- A leading `--max N` sets a positive round cap (default 10). Later entries,
  including `--max`, belong to the workflow.
- Treat the rest as a task or `/<name>` plus arguments. Read
  `.omp/commands/<name>.md` first, then fall back to `commands/<name>.md`
  under `PI_CODING_AGENT_DIR` (default `~/.omp/agent`). Fill its placeholders
  without splitting argument entries.
- Without a task, replay the last workflow the user started here, with its
  arguments and later scope corrections. Skip questions and advisor notes.
  Match an expanded command to its file and recover substituted arguments;
  for an earlier `/repeat`, use its ledger.
- If the cap is invalid, the target is `/repeat`, or the workflow or its
  required arguments cannot be resolved, ask before starting.

Resolve the workflow's scope, input (including the selected report for
`/review-resolve`) and checkout route before dispatching reviewers. Keep that
scope across rounds unless the user changes it. Honor the workflow's stops
for missing inputs, prerequisites or authority; they stop the loop too.
Start a ledger in `local://repeat-<N>.md` (first unused N) with the workflow,
arguments, resolved scope and cap.

## Rounds

The wrapped workflow's ordinary pass limit and report end a round, not
the loop. On a user stop, report what remains without starting another
round or End action. On a workflow-wide hold, do not start another round
or enter End to make decisions or edits; do only the checks or handoff the
workflow permits before reporting. Before round 1, identify which actions
need approval and at what step. Ask once for advance approvals covering the cap
only where that approval procedure permits batching. Before any round action
that requires approval (including paid trials), obtain it at the required
step; the cap is not approval. Defer approvals and checks only when the
workflow permits it. For `/review-resolve`, finish judging the whole selected
review, then settle its decision gate before any edits or implementation
dispatch, even for independent fixes. Neither later rounds nor End reopen
an unanswered decision or reset the workflow's approval-call limit. Set up
the chosen checkout before the first round that needs it; if isolated, use
it for all round work and defer patch-back until after final checks.

1. Dispatch fresh read-only `task` subagents. Cover every maintained file
   in scope, including tests, fixtures, manifests and SQL. Give each its
   slice, the resolved input and checkout, the workflow's procedure and bar,
   and user constraints. Request candidate locations, evidence, benefits,
   and files read or skipped.
   Omit earlier findings, verdicts, declines and round numbers.
2. Judge candidates against the code in the chosen checkout and the workflow.
   Keep earlier declines unless evidence changes. If a required decision
   remains open and blocks all edits, record the round and report the blocker.
   Skip the approval and edit steps under End. Otherwise plan checks and
   capture any needed baseline before editing. Apply and verify every
   qualifying change the workflow allows now, with one writer per file.
   Significance affects only whether to run again.
3. If another writer blocks a check, narrow it or record the blocker;
   never sleep or poll for their work.
4. Append the round to the ledger: subagent IDs, files covered and missed,
   changes kept with proof and their effect, declined and held items with
   reasons, and the first verdict that applies:
   - **Incomplete:** a reviewer failed or any maintained file went unread.
     Cover the gap next round, regardless of changes kept.
   - **Clean:** complete coverage, nothing kept.
   - **Insignificant:** complete coverage; the changes fix no reachable
     defect, change no behavior, remove no file, dependency, code path,
     duplicated rule, test, assertion or fixture, add no test for an
     untested outcome and improve no measured workflow metric. Names,
     wording, formatting, reordering and polishing this repeat's own edits
     without fixing defects are insignificant. Name what stayed the same.
   - **Productive:** any other complete round that kept a change. Name its
     effect, even for one-line or test-only changes.

   Exclude other writers' work and declined, held, repeated or reverted items
   from kept changes.
5. On Clean, Insignificant, the cap, or no available fresh subagent, go to
   End. Otherwise finish edits, checks and the ledger entry before
   dispatching the next round in a separate call, in this turn, without
   a chat reply.

Check advisor notes against the ledger and the code in the chosen checkout.
Correct a disproved verdict unless a later complete round covered the finding.
If the last verdict is no longer Clean or Insignificant and the cap allows it,
resume only if the workflow may still proceed, without reopening answered
approvals. Return the full updated report.

## End

1. Recheck only items the workflow permits deferring against the code in
   the chosen checkout. Ask once, in the workflow's format, else one radio
   group per item with file:line, evidence, old → new effect and **Leave
   unchanged**. Only a submitted selection approves; with no way to ask,
   list the choices. Do not re-ask nondeferred decisions.
2. If any items were approved, capture their needed pre-edit evidence before
   applying them under the workflow's rules, without a new round.
3. Complete the workflow's final checks after the last relevant edit.
   Reuse results that still cover that state; finish required checkout
   handoff before reporting.

## Report

1. Stop reason: a Clean or an Insignificant round (which), the cap or the
   blocker.
2. One line per round: verdict, kept changes and their effect.
3. The workflow's report, merged across rounds.
4. Held items: the answer and what was applied after the loop.
5. Files not reviewed; at the cap, what another round would still check
   and what is left open.
6. Checks and their results.
