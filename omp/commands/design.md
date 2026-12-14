---
description: Decide what to build or change without implementing it.
argument-hint: "{<decision> | <problem>}"
---

# Design

Decision: {{ args | tojson }}

If the decision is empty, ask what to decide and stop. A quote request
gets an estimate or the missing inputs only. Do not edit, prototype or
start delivery.
If the user explicitly requests implementation too, resolve
[/implement](implement.md) in the project's `.omp/commands/` first, then
`commands/` under `PI_CODING_AGENT_DIR` (default `~/.omp/agent`). If
unavailable, hold the build. Otherwise follow it instead with the complete
request. Don't run two design passes.

## Decide

Use [first principles](skill://first-principles). Honor settled constraints
and exclusions. For independent work, present the proposal and **stop for
discussion before any local investigation**. Otherwise establish the
baseline from the affected users, entry points and observable guarantees.
For new features, include what people do without them.

Use [Council](skill://council) when requested or warranted. Respect its
approval and independence requirements. If required but unavailable or
below quorum, report the gap rather than presenting a solo verdict.

Compare viable alternatives on the same scenarios. Name the best design
from scratch separately from whether adopting it is worth the disruption.
If none meets the requirements, identify the conflict and smallest change
that would make a solution possible. Resolve factual gaps with read-only
evidence; bring only consequential user choices to the user.

## Deliver a decision brief

Lead with keep, change, build, don't build, or a conditional recommendation.
Explain the mechanism, boundaries, evidence, alternative that came closest,
and what would change the verdict. Distinguish user decisions from your
recommendations. Include acceptance cases a builder can verify. Separate
independently selectable changes and flag incidental findings without fixing
them. Include material dissent or missing checks if Council ran.

Use chat unless asked to save the brief. Write only that brief to the
requested destination; ask if unspecified. Choosing or saving it doesn't
authorize edits to the product.
