---
description: Remove redundant code comments and tighten the rest without losing meaning or API guarantees.
argument-hint: "<targets…> [--focus <words>]"
---

# Trim comments

Arguments: {{ args | tojson }}

Remove comments that add nothing. Keep useful comments and API descriptions
as short as their facts allow. Change no executable code.

1. **Resolve targets.** Before `--focus`, each argument is a target; after it,
   every argument is focus, even if it names an existing path. Without it,
   arguments starting with `@` and arguments that name existing files or
   folders are targets; the rest is focus. Strip a leading `@` from targets.
   If any target is missing or none was given, ask before editing. Include
   tests and hand-authored code fixtures. Leave ordinary Markdown files
   alone, including any HTML comments in them. Authored API descriptions
   are eligible in any format. Leave commented-out code and non-doc output
   (such as CLI help) unchanged, even if they share a doc comment or string.
2. **Check what consumes the text.** Preserve directives, type annotations
   and their attachment, licenses, required docs, executable examples, and
   original wording or line positions a consumer relies on. Find the consumer
   or project rule before treating a hand-authored fixture as pinned; its
   path alone is not a reason to hold it. A check that only requires a fresh
   export does not pin the old wording.
   A file is a migration when a project migrator applies it (typically a
   numbered file under `migrations/`); other schema files are ordinary
   source. Before editing a migration, establish that it is editable under
   `rule://applied-migration-edits`: even prose can change the checksum.
   Naming a target isn't approval to edit a merged migration. Hold unproven
   cases; don't add a migration or reset a database for prose.
   For derived docs, confirm the source is in scope and its generator is
   available. Check for stale or dirty outputs before overwriting them; use
   temporary exports to separate your changes from existing drift when needed.
   Hold the source edit if regeneration would include unrelated changes or
   overwrite existing work.
3. **Trim in context.** Report existing false claims with evidence; don't
   correct them or delete them for being false. Leave the false passage
   verbatim, even if it repeats another comment.
   Delete filler, or a duplicate when the same claim survives for the same
   reader; a correct account elsewhere is not a duplicate of a false claim.
   Read the surviving home and the surrounding text; don't leave a dangling
   reference. Before shortening,
   name the facts to keep: who, under what conditions, must or may do what,
   with what effect, and why. Preserve qualifiers, exceptions, links and
   rationale; add no claims or change what causes an effect. Leave
   already-tight text alone.
4. **Verify prose parity.** Compare your patch against the pre-edit text.
   Preserve token separation and significant line breaks. Regenerate affected
   checked-in or published docs, including outputs outside the targets.
   Compare old and new at every affected published location, including
   summaries and deletions. The same facts must remain in the same fields;
   API structure and link destinations must stay the same. Use the narrow
   checks that cover the affected syntax, types, lint and docs. Allow one
   repair and recheck; undo only your own edits whose parity remains unproven.

Report what you trimmed, what you held or did not inspect and why, false
claims or code issues with evidence, and regeneration and check results.
Leave edits unstaged unless the user asks for a commit.
