---
description: Decide what to build, change, or keep. Compare with what happens if nothing changes and return a decision brief, not code.
argument-hint: "<topic>"
---

# Design

Topic (arguments in order): {{ args | tojson }}

If the topic is empty, ask what to design or reconsider and end the turn.

If asked only for a council quote, estimate its scope, cost and time, or
name what's missing for a credible quote. Stop without design work or dispatch.

An explicit request to build, including "decide and then build it", goes
straight to the active `/implement` procedure; do not run the design steps
below first. Pass the full request, chosen outcomes and settled constraints;
if the user must invoke it, give the exact invocation. Choosing or saving a
design does not authorize implementation, and asking to build does not waive
separate action approvals.

## 1. Frame the decision

Name who needs what outcome, at the level the user asked about, and what is
out of scope. Treat stated requirements and prior decisions as settled unless
the user reopens them. Investigate adjacent code only as evidence for this
decision. Do not edit code, prototype, seek spec approval, or plan a build.

If the user requires a council but withheld launch approval, obtain it
before dispatch; a budget ceiling does not settle it. If the required
council cannot run or lacks quorum, report that and stop. When the required
council can proceed, give members a read-only brief with the decision,
constraints and exclusions, but not your answer. Use Answer → Review →
Decide in [Council](skill://council), not Act. Gather the evidence below
while members work. If no council is required, work solo.

## 2. Compare with doing nothing

Trace how callers reach the behavior and what they rely on, including
separate entry points for different users. For a new feature, trace what
users do without it. Cite deciding facts separately from assumptions;
measure a bound only if it could change the choice, using read-only evidence.

Compare doing nothing with genuinely different options, including a clean
sheet when relevant. Judge them on the same scenarios and requirements;
name what each gains and gives up. Prior art is evidence, not a requirement.
Reject any option that fails a hard requirement, even the baseline. If none
qualifies, name the conflict and smallest relaxation.

Separate the best design from scratch from whether changing the current
one is worth it. Honor stated waivers of migration effort or compatibility
in the comparison; still name affected callers and guarantees.

## 3. Resolve what could reverse the decision

Test the strongest objection with the cheapest deciding read-only evidence.
Finish any council's Review and Decide before putting its open questions to
the user. For an unresolved deciding fact or policy, give the recommendation
under each plausible answer and say what would settle it. If only the user
can settle it, ask in one focused `ask` or chat round. If unanswered or timed
out, keep the brief conditional.

## Decision brief

- **Verdict:** keep, change, build, don't build, or conditional; say why first.
- **Evidence and trade-offs:** baseline, decisive facts and their sources,
  serious alternatives and why they lose.
- **Design:** intended behavior, boundaries and consequences; number
  recommendations the user can choose independently. Distinguish your
  recommendation from a choice the user has made.
- **What could change the verdict:** deciding assumptions, unresolved choices
  and material dissent. If council ran, name missing members or reviews.
  If it was optional and not ruled out, offer it only if independent answers
  could change a consequential decision; name the question.
- **Incidental findings:** separate them for `/verify`, `/improve` or
  `/simplify`; don't fix them here.

Give the brief in chat. Save only the brief if asked, to the requested
destination (ask where if unspecified); leave it unstaged and uncommitted.
