---
description: Decide what to build or change without implementing it.
argument-hint: "{<decision> | <problem>}"
---

# Design

Request: {{ args | tojson }}

- **No problem or decision:** ask what to decide and stop.
- **Estimate only:** give the estimate or list missing inputs and stop.
- **Explicit build request:** look for [/implement](implement.md) first in
  `.omp/commands/`, then in `$PI_CODING_AGENT_DIR/commands/` (default
  `~/.omp/agent/commands/`). If found, follow it for the whole request instead
  of continuing here. If unavailable, don't build.

While designing, stay read-only. If the user asks to save the design, write only
that, asking for the destination if unclear. Choosing or saving a design doesn't
authorize a build.

Follow [first principles](skill://first-principles) and use
[Council](skill://council) when requested or warranted. Unless doing independent
research, trace how affected users work today, where they start and what
guarantees they rely on.

Lead with the recommendation, scope and testable acceptance cases. If nothing
qualifies, lead with the conflict and the smallest change that resolves it.
Separate user decisions from recommendations and list independently selectable
changes. Flag incidental findings.
