---
description: Trim code comments and API descriptions without losing meaning.
argument-hint: "<path>..."
---

# Trim comments

Paths: {{ args | tojson }}

No updates or report.

## Scope

Strip one leading `@` per path. Stop if no paths were given or any is missing.

Edit only comments and authored API descriptions in those paths, including tests
and fixtures. Skip ordinary Markdown, CLI output, vendored and generated files.

Skip shared migrations and those of uncertain status. Edit other merged
migrations only with prior file-specific approval.

Keep notices, annotations, required docs, executable examples and directives in
place. Skip edits that could change behavior or contracts, or break tools, tests
or outputs.

## Trim

Check conflicting claims against contracts, callers and tests. Leave unresolved
ones intact.

Assume language fluency, not project knowledge. Cut what readers can infer:

- API descriptions: from the interface alone.
- Other comments: from nearby code.

Also cut decoration, edit history, abandoned commented-out code, resolved TODOs
and verified obsolete claims.

Keep hidden constraints, caller obligations and reasons a tempting change would
fail. Repeat only for distinct audiences that need the information.

Above a timestamp sort, drop `Sort by timestamp.` Keep
`Replay requires ties to stay in arrival order.`

Rewrite what remains only if it is unclear or wordy. Use plain words and project
terms. Preserve technical distinctions, conditions, exceptions, uncertainty,
sources and removal criteria. Never invent facts or intent.

## Verify

Run relevant checks and verify affected outputs. Undo only your unverified
changes and recheck.
