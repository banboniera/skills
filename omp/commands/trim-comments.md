---
description: Remove redundant code comments and tighten the rest without losing meaning or API guarantees.
argument-hint: "<targets…> [--focus <words>]"
---

# Trim comments

Arguments: {{ args | tojson }}

Trim comments and authored API descriptions without changing code or meaning.

## Resolve scope

Before `--focus`, every argument is a target; after it, every argument is
focus, even if it is an existing path. Without `--focus`, arguments starting
with `@` and existing files or folders are targets; the rest is focus. Strip
one leading `@` from targets. If any target is missing or none was given,
ask before editing.

Include tests and hand-authored code fixtures. Leave ordinary Markdown
(including HTML comments), commented-out code and non-doc output such as CLI
help unchanged. Authored API descriptions qualify in any format.

## Decide what can change

- Read the surrounding text and find its consumers. Preserve directives and
  type annotations with their attachment, licenses, required docs, executable
  examples, and any wording or line positions a consumer depends on. A fixture
  path alone does not pin text; find the consumer or rule. A check requiring
  a fresh export does not pin the old wording.
- Even prose can change a migration checksum. Leave migrations applied to a
  shared database alone. If the project has never been deployed to a shared
  environment, trim a merged migration only with explicit approval for that
  file. If its status is unclear, leave it alone. Never add a migration or
  reset a database for prose.
- Leave false claims verbatim and report them with evidence. Otherwise delete
  filler. Delete a duplicate only if the same claim survives for the same
  reader; check the surviving text and references. Before shortening, identify
  who must or may do what, when, with what effect, and why. Preserve conditions,
  exceptions, links and rationale; add no claims or change causation.

## Preflight derived docs

Before editing prose with derived outputs, confirm its source is in scope
and its official generator is available. Regenerating the full output set
must not include unrelated drift or overwrite existing work. Before any
generator run, even a temporary pre-edit export, identify its inputs,
destinations and effects. Use a local export that cannot overwrite any
existing work. When needed, compare the export with existing outputs to
find stale or locally modified outputs. If these checks fail, leave the
affected source passages unchanged and proceed only with independent edits.
Identify syntax, type, lint and doc checks before editing.

## Edit and verify

Apply only cleared trims. Compare with the
pre-edit text, preserving token separation and significant line breaks.
Regenerate affected checked-in or published artifacts locally, even outside
the targets. Compare every affected published location, including summaries
and deletions: facts stay in the same fields, and API structure and link
destinations stay unchanged. Run narrow syntax, type, lint and doc checks that
cover the edits. Allow one repair and recheck; if parity remains unproven,
undo only your affected source and derived edits, then verify the remaining
changes and their outputs before reporting.

## Report

List what you trimmed, what you held or did not inspect and why, false claims
or code issues with evidence, and regeneration and check results. Leave edits
unstaged unless the user asks for a commit.
