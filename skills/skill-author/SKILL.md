---
name: skill-author
description: "Create, fix, simplify, merge, move or retire a skill. Turn a workflow or correction into lasting instructions. Edit agent guidance, rules, commands or agent definitions. For diagnosis alone use harness-review."
---

# Skill author

## Check the request

Stay within scope. Recommend other fixes without applying them. Get explicit
approval before paid calls. Leave changes uncommitted unless asked.

- **Diagnosis only:** use [harness-review](skill://harness-review). Reuse
  existing findings.
- **Wording only:** return the text. For an in-place edit, preserve the
  [contract](references/writing.md#edit-without-changing-the-contract)
  and verify the files.
- **Comparison only:** use `/bench`. Measurement doesn't authorize edits.

## Choose what to change

Teach the decision an agent might get wrong: **what to notice, what to do
and when to do something else.**

Compare a real request and accepted result with a correction or near miss.
What did the expert notice? What can the agent already do or look up?
For unfamiliar work, check current primary sources, implementations and
tests. Ask for an example only if the choice remains unclear. New skills
don't require a prior failure. See the
[worked example](references/writing.md#extract-a-decision).

| Need | Use |
| --- | --- |
| Reusable judgment | A skill; extend a close match |
| Repeatable operation | Script or check |
| Missing capability or confusing interface | Tool or better default |
| Mandatory boundary | Permission check or blocking hook before the action |
| Project fact or role constraint | Context, scoped rule or assignment |
| Explicit action with arguments | Command or manual skill |
| One-off detail or reliable behavior | No new guidance |

Find the maintained source and a [route](references/omp-delivery.md) that
reaches the right agent in time. Before replacing or retiring guidance,
[check its consumers](references/writing.md#move-or-retire).

## Define success before editing

Preserve the baseline, including local edits. Derive checks from the goal,
not the candidate. Choose a typical request, a different task needing the
same judgment and a near miss. For a gate, include a forbidden attempt and
permitted work. Use `/bench` to set comparison criteria, cases and costs
before tuning. Capture any evidence the edit would invalidate.

## Write

For a skill, put `SKILL.md` one level below the skills root. Match `name`
to its folder. Describe when to select it in the user's words. Distinguish
the nearest alternative. Keep the procedure in the body.

Lead with the outcome. Put exceptions, approvals and stop conditions before
the action. Explain how to check success and recover from failure.
Link optional details where needed. Update callers and examples together.
See [writing patterns](references/writing.md#write-for-the-decision).

## Verify and report

Run project checks, helper tests and offline regressions. From the project
root run `python3 "$(realpath skill://skill-author/scripts/audit.py)"`.
Inspect the findings and [test delivery](references/omp-delivery.md#probes).
Fix failures and repeat affected checks.

Report what changed and why. Separate file validity, delivery, behavior and
measured improvement. Name untested claims. For trims, give both sizes.
