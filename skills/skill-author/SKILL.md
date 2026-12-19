---
name: skill-author
description:
  "Create, fix, simplify, merge, move or retire a skill. Turn a workflow or
  correction into lasting instructions. Edit agent guidance, rules, commands or
  agent definitions. For diagnosis alone use harness-review."
---

# Skill author

## Check scope and permissions

[harness-review](skill://harness-review) diagnoses; `/bench` measures. Neither
authorizes edits. Get approval before spending. Commit only on request.

Before editing guidance, even during other work, read this skill in full. After
the last edit, [verify the result](#verify-and-report) and audit supported
guidance files. If nothing changed, skip edit-only checks.

- **Suggestions:** return text.
- **Refinement:** change wording or structure without changing decisions.
- **Fixes and improvements:** change behavior when the task calls for it. State
  which decision should change, for whom and why. Preserve the rest of the
  [contract](references/writing.md#edit-without-changing-the-contract). Report
  unrelated improvements separately.

## Choose what to change

[Check unfamiliar facts](references/writing.md#facts-and-authority). Contrast a
success with a correction or near miss. Use sanitized examples, not transcripts.
Identify [the decision](references/writing.md#extract-a-decision): what to
notice, what to do and when not to.

When creating or revising guidance, ask what would be lost without each step.
Omit steps that no required outcome depends on.

**Prefer executable behavior over instructions.** For predictable, repeated or
error-prone work, reuse a tool or check before writing a
[script](references/writing.md#scripts).

Even when a decision requires judgment, automate evidence collection and
objective checks where possible. Explain in prose when to run the tool, how to
decide and which exceptions apply. Enforce mandatory boundaries even if the
agent skips the check.

| Need                                      | Use                                                 |
| ----------------------------------------- | --------------------------------------------------- |
| Reusable judgment                         | Skill; extend a close match                         |
| Repeatable operation                      | Script or check                                     |
| Missing capability or confusing interface | Tool or better default                              |
| Mandatory boundary                        | Permission check or blocking hook before the action |
| Project fact or role constraint           | Context, scoped rule or assignment                  |
| Explicit action with arguments            | Command or manual skill                             |
| One-off detail or reliable behavior       | No new guidance                                     |

Find the maintained source, its [delivery path](references/omp-delivery.md) and
its [callers](references/writing.md#move-or-retire).

## Define success first

Preserve the baseline, including local edits. Before trimming guidance, record
its starting size.

Identify the tools, roles and inputs needed to observe the result. Record
expected decisions for a typical task, another task requiring the same judgment
and a near miss. For a behavior change, include a case that should improve and
one at risk that must still work. For gates, test both permitted and forbidden
actions.

Plan the `/bench` evaluation:

- **Inspect** deterministic fixes offline.
- **Explore** by comparing results with and without a new skill. For a revision,
  compare with the previous version. Test removal if the skill may be redundant.
- **Confirm** shared defaults, consequential changes and improvement claims.
  Before creating or opening fresh cases, freeze both profiles, the sampling
  plan, model, limits and decision rules. Keep the fresh cases hidden from the
  skill author.

## Write

Edit the maintained source. In `skills/<name>/SKILL.md`, match `name` to the
directory name. Describe when to use the skill in the user's words. Distinguish
it from the nearest alternative.

Put goals, exceptions and approvals before the
[steps](references/writing.md#write-for-the-decision). Include verification and
recovery. Link optional details. Update callers and examples together.

## Verify and report

Compare the final instructions with the pre-edit baseline in context. For each
change, what now qualifies or no longer qualifies? Which actions does each
condition govern? Where readings differ, try a case that distinguishes them.
Replay the original cases against the recorded expectations. Correct unintended
differences and recheck. Structural checks can't establish that decisions stayed
the same.

Run project checks, helper tests and offline regressions on the final files.
After any further edit, even a reflow, rerun affected checks.

**Guidance audit:** For unsupported files such as watchdog YAML, use
format-specific checks instead.

For supported guidance, choose the audit scope:

- When moving, renaming or deleting files or headings, omit `--files` to check
  incoming references.
- Otherwise, for a [file-specific audit](references/omp-delivery.md#probes),
  append `--files PATH ...` instead of filtering output. Use exact paths
  relative to the checkout root.

Run the audit from the project root:

```sh
S="$(realpath skill://skill-author/scripts/audit.ts)"
bun --no-install --no-env-file --config=/dev/null "$S"
```

Check the audit's exit status. A nonzero status means the audit failed. Even
with exit status 0, review the findings.

Test delivery and use `/bench` for the planned evaluation.

Report what changed, why, any verification gaps and what remains unknown.
Distinguish file validity, delivery, behavior and measured improvement. For
trims, give before and after sizes. For pilots, state what to watch and when to
revert.
