---
description: Trim code comments and API descriptions without losing meaning.
argument-hint: "<path>..."
---

# Trim comments

Paths: {{ args | tojson }}

Work silently: no updates or report.

## Scope

Strip one leading `@` per path. Stop if no paths were given or any is missing.

Edit only comments and authored API descriptions within targets, including
tests and fixtures.

- Skip ordinary Markdown, CLI output, vendored code and generated files.
- Skip shared migrations and migrations of uncertain status.
- For other merged migrations, edit only with prior file-specific approval.

Preserve behavior and contracts. Skip edits that risk breaking tools,
tests or outputs. Preserve notices, annotations, required docs, executable
examples and directives in place.

## Trim

Check conflicts against contracts, callers and tests. Leave unresolved
claims intact.

Assume language fluency, not insider knowledge. Keep hidden constraints,
caller obligations and reasons a tempting change would fail. Keep
duplicates only when distinct audiences need them.

Cut what readers can reasonably infer:

- For API descriptions, use the interface alone.
- For other comments, use nearby code.

Remove narration, obvious summaries, signature paraphrases, decoration,
edit history, abandoned commented-out code, resolved TODOs and verified
obsolete claims. If nothing essential remains, delete without replacement.

Above a timestamp sort, drop `Sort by timestamp.` Keep
`Replay requires ties to stay in arrival order.`

## Rewrite

Leave clear, concise essential comments alone. Cut preambles, filler,
repetition and self-praise. Lead with concrete facts. Use plain words,
precise verbs and project terms. Name who must act when relevant. Explain only
non-obvious reasons or consequences. Never invent facts or intent.

Minimize words without losing technical distinctions, conditions,
exceptions, uncertainty, sources or removal criteria.

## Verify

Run relevant checks and verify affected outputs. Undo only your unverified
changes and recheck. Leave edits unstaged.
