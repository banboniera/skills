---
name: skill-author
description: "Create, fix, simplify, merge, move or retire a skill. Turn a workflow or correction into lasting instructions. Edit agent guidance, rules, commands or agent definitions. For diagnosis alone use harness-review."
---

# Skill author

## Check scope and permissions

[harness-review](skill://harness-review) diagnoses; `/bench` measures.
Neither authorizes edits. Get approval before spending. Commit only on request.

For suggestions, return text. For edits, follow the request:

- **Refine** wording or structure without changing decisions.
- **Fix or improve** behavior when the task calls for it. State which
  decision should change, for whom and why. Preserve the rest of the
  [contract](references/writing.md#edit-without-changing-the-contract).
  Report unrelated improvements separately.

## Choose what to change

[Check unfamiliar facts](references/writing.md#facts-and-authority).
Contrast a success with a correction or near miss. Use sanitized examples,
not transcripts. Identify [the decision](references/writing.md#extract-a-decision):
what to notice, what to do and when not to.

**Prefer executable behavior over instructions.** When creating or revising
skills and rules, drop unnecessary steps. For predictable, repeated or
error-prone work, reuse a tool or check before writing a
[script](references/writing.md#scripts).

Even when a decision requires judgment, automate evidence collection and
objective checks where possible. Explain in prose when to run the tool,
how to decide and which exceptions apply. Enforce mandatory boundaries
even if the agent skips the check.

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

Preserve the baseline, including local edits. Identify the tools, roles and
inputs needed to observe the result. Record expected decisions for a
typical task, another task requiring the same judgment and a near miss.
For a behavior change, include a case that should improve and one at risk
that must still work. For gates, test both permitted and forbidden actions.

- **Inspect** deterministic fixes offline.
- **Explore** by comparing results with and without a new skill. For a
  revision, compare with the previous version. Test removal if the skill
  may be redundant.
- **Confirm** shared defaults, consequential changes and improvement claims.
  Before creating or opening fresh cases, freeze both profiles, the sampling
  plan, model, limits and decision rules. Keep the fresh cases hidden from
  the skill author.

## Write

Edit the maintained source. In `skills/<name>/SKILL.md`, match `name` to
the directory name. Describe when to use the skill in the user's words.
Distinguish it from the nearest alternative.

Put goals, exceptions and approvals before the
[steps](references/writing.md#write-for-the-decision). Include verification
and recovery. Link optional details. Update callers and examples together.

## Verify and report

Replay the cases and compare the decisions with the recorded expectations.
Correct unintended changes and recheck. Run project checks, helper tests
and offline regressions.

From the project root, run `python3 "$(realpath skill://skill-author/scripts/audit.py)"`.
For a [file-specific audit](references/omp-delivery.md#probes), append
`--files PATH ...` instead of filtering output. Check the exit status and
review the findings.

Test delivery and use `/bench` for the planned evaluation.

Report what changed, why and what remains unknown. Distinguish file validity,
delivery, behavior and measured improvement. For trims, give before and
after sizes. For pilots, state what to watch and when to revert.
