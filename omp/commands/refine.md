---
description: Refine instructions without changing behavior.
argument-hint: "[<path>...]"
---

# Refine

Make the right action easy to find and understand.

## Scope

Paths: {{ args | tojson }}

Strip one leading `@` per path. With no paths, use the guidance under
discussion. If any target is missing or unclear, ask before editing.
Edit only instructions in the selected files and directories, including
rules, skills, commands, prompts and agent definitions.

Preserve who acts, when and with what result. Keep requirements,
recommendations, permissions and prohibitions distinct. Preserve triggers,
limits, exceptions, metadata, references and required syntax.
Skip edits that might change behavior.

## Run five passes in order

**Start every pass by reading each target file in full from disk**, even
if the previous pass changed nothing. Work only from the version just
read. If a file changes unexpectedly, reread it and restart the pass
for that file.

On the first read, record expected decisions for a typical case and
relevant exceptions. Use these expectations only for final verification.

At the end of each pass, compare proposed edits with the text just read.
Save only improvements. If none are needed, leave the file unchanged.

1. **Group** instructions by task or decision. Use descriptive headings.
   Keep exceptions beside the rules they qualify.
2. **Cut** passages readers can skip without losing meaning.
   Keep examples that clarify scope, reasons that prevent mistakes and
   repetition needed by different readers or at different steps.
3. **Order** instructions by when readers need them. Put conditions,
   prerequisites and approvals before the actions they govern. Preserve
   rule precedence and execution order.
4. **Clarify** each instruction. State concisely who does what, when and
   with what result. If plausible readings imply different actions, choose
   one only if the evidence supports it. Never invent a requirement.
5. **Review every word** in context. Cut filler. Replace a word only if
   another conveys the same meaning more clearly or precisely. Prefer
   specific verbs and familiar terms. Use one term per concept.

## Verify

Replay the cases against the final instructions. Compare the decisions
with the recorded expectations. Correct any behavior changes you introduced
and recheck.

Run applicable project checks. Report changes, check results and unresolved
ambiguities. If no edits were needed, say so.
