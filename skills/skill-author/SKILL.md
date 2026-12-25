---
name: skill-author
description:
  "Create, fix, simplify, merge, move or retire a skill. Turn a workflow or
  correction into lasting instructions. Edit agent guidance, rules, commands or
  agent definitions. For diagnosis alone use harness-review."
---

# Skill author

Read this skill in full before any guidance edit. For suggestions, return text.
[Diagnosis](skill://harness-review) and `/bench` comparisons don't authorize
edits. Get required approvals before acting. Always ask before spending. Commit
only on request.

## Identify the decision

Who acts, on what signal, and when should they stop?
[Check the facts](references/writing.md#facts-and-authority). Contrast a success
with a [near miss](references/writing.md#extract-a-decision) using sanitized
examples, not transcripts.

- **Simplify:** change wording or structure without changing decisions.
- **Fix or improve:** state which decision should change and why.
  [Protect the rest](references/writing.md#edit-without-changing-the-contract).
- **Move, merge or retire:**
  [trace callers](references/writing.md#move-or-retire) and verify that each
  duty still reaches the right audience or is obsolete.

## Choose where it belongs

Don't add guidance for one-offs or behavior that already works reliably. Prefer
an existing tool or a better default.

- **Repeatable work and objective checks:** automate with a
  [script](references/writing.md#scripts) if needed.
- **Mandatory limits:** enforce with permissions or blocking hooks, not
  reminders.
- **Judgment:** extend the closest matching skill if one exists.
- **Explicit actions with arguments:** use commands.
- **Facts and duties:** put project facts in context, task facts in the
  assignment and recurring duties in the agent definition or a scoped rule.

Check [what the agent receives before acting](references/omp-delivery.md).

## Write and test

Preserve the original, including local edits. Record size before trimming.

Shared defaults, consequential changes and improvement claims require `/bench`
confirmation. Keep fresh confirmation cases hidden from the skill author. Freeze
the full design **before creating or opening those cases**.

Before editing, specify expected actions for a typical request, another task
requiring the same judgment and a near miss. For fixes, include a case at risk
of regression. For gates, cover both allowed and forbidden actions.

Edit the maintained source. For skills, match `name` to the directory name.
Describe when to use the skill in the user's words and distinguish it from the
nearest alternative.

Put approvals and exceptions before the
[steps](references/writing.md#write-for-the-decision). Explain how to verify the
result and recover from failure. Keep only the steps needed for a required
outcome. Link optional details. Update callers and examples together.

## Verify and report

If nothing changed, skip edit checks. Otherwise compare the final instructions
with the original. Replay the cases against the expected actions. Check who
qualifies and which actions each condition governs. Fix unintended differences.

Run relevant project checks and helper tests after the last edit.

**Audit supported guidance** from the project root. For unsupported files such
as watchdog YAML, use format-specific checks instead.

- If you moved, renamed or deleted files or headings, run the command as shown
  to check incoming links.
- Otherwise, append `--files PATH ...` with exact checkout-relative paths.

```sh
S="$(realpath skill://skill-author/scripts/audit.ts)"
bun --no-install --no-env-file --config=/dev/null "$S"
```

A nonzero exit status means the audit failed. Review findings even on success.

**[Test delivery](references/omp-delivery.md#probes)** for affected roles.

**Use `/bench` to compare agent behavior** on relevant tasks, not to validate
wording. Compare revisions with the original. For new or potentially redundant
skills, compare results with and without the skill.

**Report** what changed and why, before and after sizes for trims, and any gaps.
Distinguish file validity, delivery, observed behavior and measured improvement.
For pilots, name the signal to watch and when to revert.
