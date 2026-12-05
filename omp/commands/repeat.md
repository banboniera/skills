---
description: Repeat a workflow with fresh subagents until a fully covered round keeps nothing or only insignificant changes, or a round cap.
argument-hint: "[--max N] [/command args… | task]"
---

# Repeat

Done when one fully covered round keeps no change or only insignificant ones,
or the round cap is reached; held approvals were asked once, and the report
shows every round.

Arguments: {{ args | tojson }}

## Target

- A leading `--max N` (positive integer) sets the round cap; default 10. Later
  entries, a `--max` included, belong to the workflow.
- The rest is the workflow: `/<name>` with its arguments, or a plain task. For
  `/<name>`, follow `.omp/commands/<name>.md` in the project, else
  `commands/<name>.md` in the agent directory (`PI_CODING_AGENT_DIR`, default
  `~/.omp/agent`), filling its argument placeholders from the remaining
  entries, each entry kept whole.
- Nothing left: repeat the last workflow the user started in this
  conversation, with its arguments and later scope corrections; skip
  questions and advisor notes in between. A command shows there as its
  expanded body: match it to a command file, and take its arguments from
  where that body substituted them. For an earlier `/repeat`, take the
  workflow its ledger records.
- If the cap is invalid, the workflow is `/repeat`, or the workflow or an
  argument it needs cannot be resolved, ask and start no round.

Keep the ledger in a new `local://repeat-<N>.md`, N the first unused number;
record the workflow, its arguments and the cap first.

## Rounds

The workflow's own pass limit, early stop and report end a round, not the
repeat. Its approval questions wait for the end, except one every round
needs to run at all (paid trials): ask it once before round 1, for the whole
cap. Checks it reserves for the end run once, at the end.

1. Dispatch fresh read-only `task` subagents whose slices cover every
   maintained file in scope: tests, fixtures, manifests and SQL included.
   Brief them with the workflow's procedure and bar, the user's constraints
   and their slice. Ask for each candidate's location, evidence and benefit,
   and the files they read and skipped. Leave out earlier findings, verdicts,
   declines and round numbers.
2. Judge each candidate against the live code by the workflow's bar. Apply
   and verify what meets it, one writer per file. Every change that meets it
   is applied however small, test-only included; significance in step 4
   decides only whether another round runs. Decline one below the bar, with
   the bar's reason. Keep an earlier decline of a re-proposed item unless its
   evidence is new. Hold only work gated by the workflow or standing rules,
   with its dependents; apply the rest in this round.
3. When another writer's change blocks a check, run a narrower check or
   record the blocker, and go on; do not sleep or poll for their work.
4. Append the round to the ledger: subagent IDs, files covered and missed,
   changes kept with proof and their effect, declined and held items with
   reasons, and the first verdict that applies:
   - **Incomplete:** a subagent failed or a maintained file in scope went
     unread, whatever was kept. Cover the gap next round.
   - **Clean:** everything covered, nothing kept.
   - **Insignificant:** everything covered, and the kept changes together fix
     no reachable defect; change no behavior; remove no file, dependency,
     code path, duplicated rule, test, assertion or fixture; add no test for
     an untested outcome; and raise no metric the workflow measures (a
     testing-guidance goal metric, for one). Examples: names, wording,
     comments, formatting, reordering, reshaping lines inside one function,
     reworking this repeat's own edits without fixing a defect in them; such
     polish stays insignificant even when the workflow asked for it. Name
     what stayed the same.
   - **Productive:** any other round that kept a change. Name its effect; a
     one-line or test-only change can be productive.

   Declined, held and repeated items, withdrawn or reverted edits and other
   writers' edits are not kept changes.
5. On Clean or Insignificant, or at the cap, go to End. Otherwise, once this
   round's edits and checks have returned and its ledger entry is written,
   dispatch the next round in a separate call, in this turn, with no chat
   reply. If no fresh subagent can run, go to End as blocked.

An advisor note, during the loop or after the report, is evidence: check it
against the live code and the ledger. If it proves a verdict wrong (a file
went unread, a change called insignificant fits a term above), correct the
ledger; then, if the last round is no longer Clean or Insignificant and the
cap is not reached, resume the loop, keeping answered approvals as answered.
A finding about an earlier round that a later fully covered round reviewed
reopens nothing. Answer with the full updated report, not only a reply to the
note.

## End

1. Recheck held items against the live code. Ask once, in one `ask` form in
   the workflow's format, else one radio group per item with file:line,
   evidence, old → new effect and **Leave unchanged**. Only a submitted
   selection approves; with no way to ask, list the choices.
2. Apply approved items under the workflow's rules, without a new round.
3. Run the workflow's final checks after the last edit.

## Report

1. Stop reason: a Clean or an Insignificant round (which), the cap or the
   blocker.
2. One line per round: verdict, kept changes and their effect.
3. The workflow's report, merged across rounds.
4. Held items: the answer and what was applied after the loop.
5. Files not reviewed; at the cap, what another round would still check
   and what is left open.
6. Checks and their results.
