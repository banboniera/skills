---
name: evaluating-guidance
description: "Use to audit existing omp guidance, answer why a rule or line is there, or trace a repeated agent mistake to it. Not for writing guidance no failure calls for (writing-guidance) or for trials (testing-guidance)."
---

# Evaluating guidance

Give each in-scope decision an evidence-backed verdict. Fix what the
evidence supports and report what it cannot settle.

From a project, report changes to user-level guidance (`~/.omp/agent/`)
instead of making them, unless asked.
Change code, contracts, settings or another repository only when the request
covers them. Ask before paid probes or trials.

## Scope

- **A target's text** ("is this rule right?", "why is this here?", "can this
  go?"): read the code, docs and remaining guidance. Read sessions only if
  they could change a verdict.
- **A named incident** (given sessions, jobs or dates): [scan](references/session-coordination.md#scan)
  a window covering the named sessions, then use [Session analysis](references/session-analysis.md)
  to read only their packets and settle the disputed decisions. Count only
  those sessions; never `record` the scan.
- **A whole window** ("review everything since…", "how widespread is it?"):
  follow [Window audit](references/session-coordination.md#window-audit);
  it returns here for each target's verdict.

## Audit

For each decision the target governs, name who makes it, when, and the
nearest exception. Ask these questions in order and note each answer; stop
gathering evidence when more cannot change the verdict. Act only in Fix.
For always-loaded sizes and dangling references across targets, run
`python3 "$(realpath skill://writing-guidance/scripts/audit.py)"`.

1. **Right?** Read the text literally, exceptions included, then check it
   against sources it does not control:
   - **Facts:** the code, its callers and the docs for the version in use.
     Neither the target nor the project's docs settle a claim about a tool,
     library, harness or practice: check it against that tool's primary
     documentation for the version in use, current web sources (changelogs,
     issue trackers) and how maintained real-world codebases make the same
     decision. Cite each source with its version or date.
   - **Authority:** did the user authorize the action, can this agent's role
     perform it, and does it agree with other instructions for the decision,
     including user-level guidance
     ([Facts and authority](skill://writing-guidance/references/writing.md#facts-and-authority))?

   *Fails:* give the verdict “correct” if the text contradicts a verified
   fact or user policy. Give “ask the user” if only the user can decide.
   List code that relies on the wrong text.
2. **Reaches?** Does it reach the deciding agent before the decision, on the
   tasks it governs, and stay quiet on other work? Trace the route from that
   agent's working directory and role: context files, triggered rules, skill
   listing, assignment. `omp ttsr list --json` and `omp skill list --json`
   there show discovery, not delivery; a session shows what arrived (the
   named-incident route above). *Fails:* move the text to the narrowest
   home that reaches the agent in time
   ([Where it belongs](skill://writing-guidance/references/writing.md#where-it-belongs)),
   or name the trigger, description or assignment to fix. Reword the text
   only to address a problem found in the Right? step.
3. **Needed?** Assuming it arrives in time, what would the agent lose if this
   text and every other proposed cut were gone? Compare with the code,
   `--help`, check output and the remaining guidance for the same agents,
   inputs, timing and exceptions. A check after the action cannot replace a
   stop before it; no recorded failure does not prove a line unneeded; a
   claim about what the model does unprompted needs runs with and without
   the text. When the reason for a line is unclear, find why it was added
   (`git log -S '<phrase>' -- <file>`) and keep that failure prevented.
   *Fails:* the verdict is remove, even when Reaches? also failed.
4. **Followed?** Did the agent comply after the text reached it in time?
   Without such a run, answer "not observed". *Fails:* attribute it per
   [Attribution](references/session-analysis.md#attribution) and look for a
   conflict or ambiguity the agent met; for a model, tool or task failure,
   change no guidance.

Give each decision one verdict: keep, correct, move (name the home), replace
with a check, remove, add, ask the user, or insufficient evidence.

## Fix

For an assessment-only request, propose the fixes and change nothing.
Otherwise:

1. Plan the fixes per [writing-guidance](skill://writing-guidance) step 3
   before editing. Settle scope and verification, record the shipped
   revision and choose the comparison. A code fix needs established intent,
   permission and a test that fails on the old behavior.
2. Turn each confirmed guidance failure into a `local` regression case in
   the target's dev suite ([cases.md](skill://testing-guidance/references/cases.md));
   when that is out of scope, propose the case. Finish the dev inputs before
   paid approval, and take any approved baseline before changing what it
   measures.
3. Fix the in-scope code. A requirement that must hold whatever the model
   does gets a check at the action, before harm, without waiting for a
   failure; land and verify it before cutting the prose it replaces.
4. Apply and verify each guidance fix per writing-guidance steps 4 to 6.
   Add guidance only on the evidence its step 1 requires.

## Report

Lead with the result. Per target and decision: verdict, deciding evidence,
action, and what remains uncertain; "not reviewed" with the reason. Give each
contradiction with both file:line and which text holds. Cite every counted
delivery, read and incident by transcript file and line. Leave changes
uncommitted unless asked.
