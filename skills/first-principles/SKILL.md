---
name: first-principles
description: "Use to choose the best approach to an open design problem, rethink a solution from scratch, or research independently before seeing what exists. Skip routine changes, diagnosis and reviews of a specified artifact."
---

# First principles

Decide what would solve the problem before deciding what to keep.
A request for advice is not permission to build.

**Independent design:** if the user wants a fresh solution before comparison,
asks to work from scratch, or withholds the current approach, follow
[independent research](references/independent.md) **before project discovery**.
Otherwise work in context. A request to compare existing options is not a
request to hide them.

## Derive the requirements

State who needs what outcome. Pick an ordinary case and a difficult case
that a superficially correct solution could get wrong. What would an
observer have to see in each? Separate non-negotiable behavior from
preferences, proposed mechanisms and assumptions. Respect explicit choices.

For each apparent necessity, ask what would break without it. Derive the
information, guarantees and actions needed to prevent that failure. Could
removing a step or changing who owns a decision eliminate the problem?
Don't choose a technology yet.

For example, a retried send must not duplicate a message, but two intentional
sends of identical text must both arrive. Text alone cannot distinguish
those cases. The requirement is to distinguish intent, not to install a cache.

## Research what could change the choice

In context, trace actual consumers, contracts and failure cases. Treat the
implementation as evidence of behavior, not proof that the behavior is
required. Don't reopen a settled decision without a conflicting fact.

Search by outcome and constraint before searching by product. For an open
design, examine the public web, relevant official documentation and real
implementations. Check guarantees at the applicable version. Follow a
concrete call into the deciding branch, its tests or a reported failure.
What conditions explain the choice? Do they hold here? Seek a contrasting
case where the same approach loses. Cite the source and revision beside the
conclusion it supports. A search snippet is a lead, not verification.

## Choose and challenge

Compare genuinely different mechanisms on the same cases. Include doing
nothing, removing the need and the simplest viable alternative where they
make sense. Reject any choice that violates required behavior. Missing
evidence is not a pass. Among viable choices, prefer the least complexity
that meets the user's priorities.

Try to break the favorite. Which observable result would favor its closest
rival? Check that first. Stop when further research is unlikely to change
the choice. If a decisive fact remains unknown, give a conditional answer
and the smallest check that would settle it. Ask only for a choice the
user owns.

## Report and hand off

Lead with the recommendation, how it works, why the alternative loses and
what would reverse the choice. Separate the best design from scratch from
whether changing is worth it. Account for transition cost and risk unless
waived. Keep the existing solution when it wins.

For advice, stop. For a requested build, carry the chosen behavior and its
acceptance cases into implementation. Preserve required approvals, capture
any baseline before edits, migrate affected callers and verify through them.
If a discovery invalidates the decision, pause affected work and explain
what changed before proceeding.
