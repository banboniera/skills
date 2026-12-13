---
name: skill-author
description: "Create, fix, simplify, merge, move or retire a skill. Turn a workflow or correction into lasting instructions. Edit agent guidance, rules, commands or agent definitions. For diagnosis alone use harness-review."
---

# Skill author

[harness-review](skill://harness-review) diagnoses; `/bench` measures.
Neither authorizes edits. Get approval before spending. Commit only on request.

For suggestions, return text. For in-place edits, preserve the
[contract](references/writing.md#edit-without-changing-the-contract).

## Choose what to change

**Prefer executable behavior over instructions.** When creating or revising
skills and rules, drop unnecessary steps. Reuse an existing tool or check
before writing a [script](references/writing.md#scripts) for predictable,
repeated or error-prone work.

Even when a decision needs judgment, automate evidence collection and
objective checks where possible. Keep decision criteria, exceptions and
when to run the tool in prose. Enforce mandatory boundaries independently
of whether the agent remembers to run it.

[Check unfamiliar facts](references/writing.md#facts-and-authority).
Contrast a success with a correction or near miss. Use sanitized examples,
not transcripts. Identify [the decision](references/writing.md#extract-a-decision):
what to notice, what to do and when not to.

| Need | Use |
| --- | --- |
| Reusable judgment | Skill; extend a close match |
| Repeatable operation | Script or check |
| Missing capability or confusing interface | Tool or better default |
| Mandatory boundary | Permission check or blocking hook before the action |
| Project fact or role constraint | Context, scoped rule or assignment |
| Explicit action with arguments | Command or manual skill |
| One-off detail or reliable behavior | No new guidance |

Find the maintained source, its [delivery path](references/omp-delivery.md)
and its [callers](references/writing.md#move-or-retire).

## Define success first

Preserve the baseline, including local edits. Name the expected improvement,
how to observe it and the tools, roles and inputs it requires. Test a typical
task, a different task needing the same judgment and a near miss. For gates,
test both permitted and forbidden actions.

- **Inspect** deterministic fixes offline.
- **Explore** new skills against no skill and revisions against the previous
  version. Test removal if the skill may be redundant.
- **Confirm** shared defaults, consequential changes and improvement claims.
  Freeze both profiles, sampling plan, model, limits and decision rules
  before creating or opening fresh cases. Keep them hidden from the skill author.

## Write

Edit the maintained source. Match `name` to `skills/<name>/SKILL.md`.
Describe when to use the skill in the user's words and distinguish the
nearest alternative. Put goals, exceptions and approvals before the
[steps](references/writing.md#write-for-the-decision). Include verification
and recovery. Link optional details. Update callers and examples together.

## Verify and report

Run project checks, helper tests and offline regressions. From the project
root run `python3 "$(realpath skill://skill-author/scripts/audit.py)"`.
Review findings, [test delivery](references/omp-delivery.md#probes) and
use `/bench` for the planned evaluation.

Report what changed, why and what remains unknown. Distinguish file validity,
delivery, behavior and measured improvement. For trims, give both sizes.
For pilots, name what to watch and when to revert.
