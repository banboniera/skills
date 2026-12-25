---
name: first-principles
description:
  "Choose an approach to an open design problem, rethink a solution from scratch
  or research independently before seeing what exists. Skip routine changes,
  diagnosis and reviews of a specified artifact."
---

# First principles

**Before inspecting the project:** if the user asks to start from scratch, wants
a design before comparison or withholds the current approach, follow
[independent research](references/independent.md) instead. Otherwise work in
context, including for direct comparisons.

## Derive requirements

Before choosing technology, define who needs what outcome and how to observe
success in an ordinary and a difficult case. Example: a retried message must
arrive exactly once, but two intentional sends of the same text must both
arrive. Text alone can't distinguish the cases.

Honor explicit choices. Reopen settled decisions only on contrary evidence.
Trace consumers, contracts and failures. Don't mistake current behavior,
preferences or assumptions for requirements. What breaks without each
requirement? Could removing a step or changing who decides prevent that failure?

## Test alternatives

Compare distinct designs on both cases. Include the simplest viable option and,
where relevant, doing nothing or eliminating the need. Reject designs that
violate a requirement. If you can't verify that a design meets a requirement,
don't assume it does.

Look first for evidence that favors the closest rival. Search by outcome and
constraint before product. For open designs, check public evidence, official
guarantees for the relevant version and real implementations. Trace the decisive
code path, inspect its tests or investigate a reported failure. Match conditions
to the case and cite sources and revisions inline. Snippets aren't proof.

Stop when more research is unlikely to change the decision.

## Recommend

Lead with the simplest design that meets the user's priorities. Explain how it
works, why the closest rival loses and what would reverse the choice. If an
unknown could change the choice, say which design wins under which conditions
and give the smallest check that would settle it.

Say what you'd build from scratch. Assess separately whether switching is
worthwhile, including transition cost and risk unless waived. Keep the current
design if it wins.

## Build only on request

Capture the baseline before editing. Verify both cases through the migrated
callers. If evidence overturns the choice, pause affected work and explain
before resuming.
