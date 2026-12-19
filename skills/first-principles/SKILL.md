---
name: first-principles
description:
  "Use to choose the best approach to an open design problem, rethink a solution
  from scratch, or research independently before seeing what exists. Skip
  routine changes, diagnosis and reviews of a specified artifact."
---

# First principles

Decide what would solve the problem before deciding what to keep. A request for
advice is not permission to build.

## Choose the research mode

- If the user wants a fresh solution before comparison, asks to work from
  scratch, or withholds the current approach, follow
  [independent research](references/independent.md) **before project
  discovery**. Present the proposal and **end the turn** for discussion. Wait
  for the user to ask for comparison or implementation before inspecting the
  project. Respect any remaining exclusions.
- Otherwise, work in context, including when comparing existing options.

## Derive the requirements

Respect explicit choices. Don't choose a technology yet.

State who needs what outcome. Pick an ordinary case and a difficult case that a
seemingly correct solution could mishandle. For each, identify what an observer
must see to confirm success.

Separate required behavior from preferences, proposed mechanisms and
assumptions.

For each apparent requirement, ask what would break without it. Identify the
information, guarantees and actions needed to prevent that failure. Could
removing a step or changing who decides eliminate the problem?

For example, retrying a send must not duplicate a message, but two intentional
sends of the same text must both arrive. The system must distinguish a retry
from a new send, which text alone can't do. A cache is a proposed mechanism, not
a requirement.

## Research what could change the choice

When working in context, trace actual consumers, contracts and failure cases.
Treat the implementation as evidence of current behavior, not proof of required
behavior. Don't reopen a settled decision unless a fact contradicts it.

Search by outcome and constraint before searching by product. A search snippet
is a lead, not verification.

For an open design, examine the public web, relevant official documentation and
real implementations. Check guarantees for the applicable version. Trace a
concrete call to the branch that determines the result, its tests or a reported
failure.

What conditions explain the choice? Do they hold here? Seek a contrasting case
where the same approach loses. Cite the source and revision beside the
conclusion it supports.

## Compare options

Compare genuinely different mechanisms on the same cases. Where relevant,
include doing nothing, eliminating the need and the simplest viable option.

Reject any option that violates required behavior. Don't treat missing evidence
as proof that an option works. Prefer the simplest viable option that meets the
user's priorities.

## Challenge the leading option

What observable result would favor the closest rival? Check that first. Stop
when further research is unlikely to change the choice.

If a decisive fact remains unknown, give a conditional answer and the smallest
check that would settle it. Ask the user only for decisions that are theirs to
make.

## Recommend a design and assess whether to switch

Distinguish two questions:

- What would you design from scratch?
- When comparison with the existing solution is in scope, is it worth switching?
  Account for transition cost and risk unless waived. Keep the existing solution
  when it wins.

Lead with the recommendation, how it works, why the alternative loses and what
would reverse the choice.

If the user asked only for advice, stop here.

## Hand off a requested build

Preserve required approvals. If new information invalidates the decision, pause
affected work and explain what changed before proceeding.

Capture any baseline before editing. Carry the chosen behavior and acceptance
cases into implementation. Migrate affected callers and verify the behavior
through them.
