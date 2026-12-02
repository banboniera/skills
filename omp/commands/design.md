---
description: Decide what to build, change, or keep. Compare with what happens if nothing changes and return a decision brief, not code.
argument-hint: "<topic>"
---

# Design

Topic (arguments in order): {{ args | tojson }}

If the topic is empty, ask what to design or reconsider and end the turn.

Return the best-supported decision at the level the user asked about. This
is a consultation, not brainstorming toward a build: no code edits,
prototypes, spec approval, or implementation planning. If the user asks for
working code, including “decide and then build it,” go directly to the
`/implement` handoff with the full request and its conditions.

## Council gate

If the user asks only for a council quote, estimate its scope, cost and time,
or name what prevents a credible estimate, and stop before design work.
Before running a required council, show its cost and time estimate unless
the user already approved this run. Include the roster, Answer and Review,
allowed retries and follow-ups, and stopping limits. Don't treat “use
council” or a budget ceiling as approval of an unquoted run. Once approved,
follow Answer, Review and Decide in [Council](skill://council), not Act.
Stop at the approved limit. Get a new quote and approval before adding or
substituting a member or extending the run.
If it cannot run or lacks quorum, report that rather than substituting a
solo verdict.

Otherwise work solo. Offer a council only if independent answers could
change a consequential decision; name the question it would settle.

## 1. Frame the decision

Name who needs what outcome, what is being decided, and what is out of scope.
Treat behavior the user says should or must hold as a requirement, not an
option in the comparison. Keep prior decisions unless explicitly reopened.
“How does staff access get allowed or denied?” is not “Which permissions
should each role have?” Investigate adjacent code only for this decision.
For a council, give members this exact decision, settled constraints and
exclusions in a read-only brief; keep your own answer out of it.

## 2. Compare with doing nothing

Trace how callers reach the behavior today and what they rely on. Check
separate entry points for different users even when they don't call the
named code directly. For a new feature, trace how users get by without it.
Cite deciding facts separately from assumptions. Calculate or measure a
bound only if it can change the choice, using read-only evidence.

Compare the baseline with genuinely different options that could meet the
same need, including a clean-sheet approach when relevant. Judge them on the
same concrete scenarios and constraints. For each serious option, name the
actual gain and what it gives up. Prior art supplies options and evidence, not
requirements. An option that fails a hard requirement cannot win, even if it
is what the code does today. If no option meets every requirement, name the
conflict and smallest relaxation.

Separate what you would choose from scratch from whether changing the
existing system is worthwhile. Honor any stated waiver of migration effort
or compatibility on this decision; still name any callers or guarantees the
change affects. Keeping the current design or building nothing can win.

## 3. Resolve what could reverse the decision

Test the strongest objection. Find the cheapest read-only evidence that could
change the recommendation. If a deciding fact is still unknown, show what
wins under each plausible answer and the observation that would settle it.
Give that conditional answer before asking about a deciding fact or policy
the user alone can settle, including one surfaced by the council. Use one
focused question round via interactive `ask` or in chat. If unanswered,
including on timeout, keep the brief conditional and name what remains open.

## Decision brief

- **Verdict:** keep, change, build, don't build, or conditional; say why first.
- **Evidence and trade-offs:** baseline, decisive facts and their sources,
  serious alternatives and why they lose.
- **Design:** intended behavior, boundaries and consequences; number
  recommendations the user can choose independently. Distinguish your
  recommendation from a choice the user has made.
- **What could change the verdict:** deciding assumptions, unresolved choices
  and material dissent. If council ran, identify missing members or reviews.
  Separate incidental findings for `/verify`, `/improve` or `/simplify`; don't
  fix them here.

Reply with the brief. If asked to save it, write only the brief to the
requested destination (ask where if unspecified); leave it unstaged and
uncommitted.

On an explicit request to build, follow the active `/implement` command's
procedure with the chosen outcomes and settled constraints as its request.
If the user needs to invoke it, give them the exact invocation. Agreement
with a design or a request to save it does not start implementation.
