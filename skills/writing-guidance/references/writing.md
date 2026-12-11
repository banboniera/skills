# Writing guidance

## Where it belongs

For each fact, name the decision, who makes it, when, and its source.
Choose the home by who must see the fact, what delivers it to them, and
whether it arrives before the decision, not by the file the request
mentions. Use the narrowest home that reaches the agent in time.

| Home | Holds only | Reaches |
|---|---|---|
| Code, types, configs, permissions, checks | What a machine can enforce; the failure message names the fix | The agent that trips it; prevents harm only if it runs before the action |
| Doc comments in the code | A module's or feature's contract, invariants and reasons | The agent reading that code |
| Triggered rule ([omp-delivery.md](omp-delivery.md#rules)) | One scoped decision an output reveals | Injected when an output matches |
| Rule with only a `description` | One scoped decision needed before planning | Name and description listed; body through `rule://<name>` |
| `skills/<name>/SKILL.md` | One reusable task's procedure | Listed by its description; body when chosen |
| `commands/<name>.md` | A procedure the user starts by name, with arguments | The session that runs it |
| `agents/<name>.md` | A subagent's role, model, tools, boundaries and output | That subagent; task facts go in its assignment |
| `RULES.md`, `alwaysApply` rules | The few hard constraints every agent, subagents included, must obey all session | Every request |
| `AGENTS.md` and other context files | What the project is and is not for, constraints that cut across unrelated work, the commands that build and check it, an index of when to open each rule and skill | Every request of the main session and advisors; task subagents drop files named `AGENTS.md` |
| `WATCHDOG.md` | What advisors review | Advisors |
| Nowhere | Duplicates, stale claims, generic advice, repository tours, facts the agent finds where it works, detail that changes no decision | — |

- Use git log or the session archive to find two recent tasks unrelated to
  the fact. If neither needed the fact before opening code, move it out of
  always-loaded text to a narrower home.
- An index entry or one-line pointer may stay always-loaded when agents
  demonstrably miss the target otherwise; it says when to open the target and
  never repeats it.
- User-level guidance (`~/.omp/agent/`) serves every project; a fact about
  one project goes in that project.
- Delivery depends on the installed harness, its configuration and the
  agent's cwd: check it per [omp-delivery.md](omp-delivery.md). Confirm the
  deciding agent reads the text; listing or resolving it is not enough.

## Remove or move

Move a needed fact with its exceptions. A check after the action cannot
replace guidance needed before it. No observed failure does not prove the
guidance is unnecessary.

## Facts and authority

- Check each fact at its source as you write it: the code or config, primary
  docs for a vendor or harness, the user's words for a policy. Code shows
  what exists, not what is required. Facts about another repository or
  system go stale silently: point to their source instead of copying them.
- Permissions, approval gates and prohibitions are the user's policy. Write
  one only from the user's words or a policy that already holds, and cite it
  in the report. Never add, widen, narrow or drop one on your own judgment,
  however safe it looks: ask.
- Before writing an operational command, trace what it touches (wrappers,
  defaults, shared resources, data it destroys) and confirm the policy covers
  it.
- A reason claiming outside authority (law, regulation, a vendor's or
  standard's requirement) names its source and version or jurisdiction;
  without one, state the rule as the project's decision or ask.
- Leave harness behavior (when rules fire, what loads where, tool flags) out
  of project guidance: it changes with mode, settings and version. Point to
  the harness docs and these skills.

## Each line

- Keep a line only if an agent acts differently, and correctly, because it
  read it, and could not find it in the code, configs, `--help` or check
  output it reads for the task. When unsure, measure it with a trial
  ([testing-guidance](skill://testing-guidance)).
- Name the exact path, command, type, boundary and exception.
- One home per fact; elsewhere, point to it. One term per concept.
- Rewrite instead of appending, and delete what the change makes redundant.
- Shortening check: before cutting, list the commands, flags, paths, caps,
  conditions, exceptions, approval and safety gates, and non-obvious reasons
  the text carries. Confirm each survives in the draft or at its destination;
  cut only what you can lose without changing those facts. If nothing can
  go, leave the text unchanged and say why.
- No time-relative words ("new", "currently", "for now").

## Form follows the failure

| Without the guidance, the agent… | Write |
|---|---|
| produces output of the wrong shape | the output's parts, in order |
| leaves out a required element | a slot in a template it fills in |
| should act on a condition | a conditional on an observable fact |
| knows the rule and skips it under pressure | a check or an interrupting rule; in prose, the rule with each excuse it gave and the answer |
| never saw the guidance | a home or trigger that reaches it |

- Say what to do. Naming an unwanted act makes it more likely: keep "never"
  for hard guardrails and pair it with the alternative.
- Give a real exception its own conditional. "Unless it matters" reopens the
  rule, and "this does not apply to X" still suppresses X: restructure so the
  rule cannot reach X.
- Write plain imperatives, with the reason when it is not obvious; capitals
  and repeated MUST add nothing.
- Give fragile or order-dependent steps the exact command or a script; give
  steps with several valid ways the goal, the constraints and the criterion.
- Use one complete example from a real case, not several fragments.

## Procedures

- Open with the outcome that tells the agent when to stop.
- Order steps by what must be true before each action, not by topic. Resolve
  scope, routing and prerequisites before the work that depends on them.
  State the condition, how to check it, and what to do if it cannot be
  established. Put required approvals and exceptions before the first call
  that can act, even through a wrapper. Recheck conditions that can change
  just before acting.
- Put stop, hold and undo branches before the steps they prevent. Let each
  condition decide only what it governs: in `/simplify`, another session
  using the checkout selects a temporary worktree; it does not stop the task.
- Plan checks before changing anything they need as a baseline. Run final
  checks after the last relevant edit, before claiming success or taking a
  step that requires a verified result. Don't repeat a passing check for the
  same evidence on unchanged code; a safety recheck is different. If the
  change is wrong, undo it and verify remaining work. If the approach is
  sound but the implementation fails, fix it and rerun affected checks.
- End each step with an observable result (“every caller listed with
  `file:line`”, not “understand the callers”).
- Give every repeat a cap the agent can count (iterations, money, time) and
  say what to do at the cap: report what is left. "Until it works" is not a
  cap.
- If a step is still rushed, move the later steps behind a context boundary:
  a subagent, or a file read only after the step.

## Structure

- Steps first, reference after. Inline what every path through the text
  needs; move what only some paths need into a file one link deep, and say in
  the link sentence when to read it.
- Keep a concept's rules and exceptions under one heading.
- Reuse a word the model already knows (*tracer bullet*, *red*, *seam*)
  instead of describing its behavior again.
