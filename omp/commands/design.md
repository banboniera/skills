---
description: Decide what to build or change without implementing it.
argument-hint: "{<decision> | <problem>}"
---

# Design

Decision: {{ args | tojson }}

## Identify the request

Under `/design`, do not edit, prototype or start delivery.

- **Empty decision:** ask what to decide and stop.
- **Quote:** give only an estimate or identify the missing inputs. Stop.
- **If the user explicitly requests implementation too:** resolve
  [/implement](implement.md) first in the project's `.omp/commands/`,
  then in `commands/` under `PI_CODING_AGENT_DIR` (default `~/.omp/agent`).
  If `/implement` is unavailable, hold the build. Otherwise follow
  `/implement` instead of `/design` with the complete request.
  Don't run two design passes.
- **Design only:** deliver a decision brief. Save it only if asked.

## Decide

Use [first principles](skill://first-principles). Honor settled constraints
and exclusions.

Use [Council](skill://council) when requested or warranted. Respect its
approval and independence requirements. If Council is required but
unavailable or below quorum, report the gap rather than presenting a
solo verdict.

For independent work, present the proposal and **stop for discussion
before any local investigation**. Otherwise establish the baseline from
the affected users, entry points and observable guarantees. For new
features, include what people do without them.

Resolve factual gaps with read-only evidence; bring only consequential
user choices to the user.

Compare viable alternatives on the same scenarios. If none meets the
requirements, identify the conflict and the smallest change that would
make a solution possible. Otherwise, answer two questions separately:
what's the best design from scratch, and is adopting it worth the disruption?

## Deliver a decision brief

Lead with keep, change, build, don't build, or a conditional recommendation.
Explain the mechanism, boundaries, evidence, alternative that came closest,
and what would change the verdict. Distinguish user decisions from your
recommendations. Include acceptance cases a builder can verify. Separate
independently selectable changes and flag incidental findings without fixing
them. Include material dissent or missing checks if Council ran.

Use chat unless asked to save the brief. If the user asks you to save
it but gives no destination, ask where to save it. Write only the brief
to the requested destination. Choosing or saving the brief doesn't
authorize edits to the product.
