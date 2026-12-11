# Delivery in omp

How to check that guidance reaches the deciding agent, the traps that decide
where it belongs, and authoring advice the omp docs lack. The linked docs own
the mechanics; read the one for your kind before writing. A move between
kinds changes who sees the text and when; record both.

## Probes

| Probe | Shows | Does not show |
|---|---|---|
| `omp ttsr list --json` from the agent's cwd | Triggered rules discovered | Delivery |
| `omp ttsr test [--rule <file>] --source tool --tool edit --path <path> '<snippet>'` | Whether a `condition` or `astCondition` matches; `--agent <name>` applies `agents` scoping | Live delivery: `--rule` skips project rules; `question` is never judged |
| `omp skill list --json` from the agent's cwd | Skills discovered, with their listed description and `hide` | Selection |
| `/context` in a fresh session at the agent's cwd (the user opens it) | Context files and skill listings in the prompt | What task subagents receive |
| The deciding agent's session transcript | What arrived and what it read | — |

## Context files and `RULES.md`

[Context files](omp://context-files.md). Task subagents drop files named
`AGENTS.md` but receive `RULES.md`. Native project `AGENTS.md` and
`RULES.md` come only from the nearest non-empty `.omp/`, even if it lacks
one of them. `@` imports cost the same as pasted text.

## Rules

[Matching](omp://rulebook-matching-pipeline.md),
[injection](omp://ttsr-injection-lifecycle.md).

- A `description`-only rule lists its name and description; `globs` never
  load its body. A rule with no `description`, `alwaysApply` or trigger never
  reaches the agent.
- A `question` is judged after the output and cannot prevent the action;
  `interruptMode: never` arrives after the call and cannot prevent a side
  effect. `interruptMode: always` can interrupt an eligible matching call;
  it does not enforce a prohibition on retries. For a requirement that must
  hold on every attempt, enforce it where the action runs.
- Edit matchers see only the text a call adds, not existing code.
- Put the fix first, in a few lines: the rule arrives mid-action.
- Also trigger on the nearest workarounds: an agent stopped on `as any`
  reaches for `as unknown as T` or `: any`.
- `/omfg <what went wrong>` drafts a triggered rule; review it against
  [writing.md](writing.md).

**Checks:**
`python3 "$(realpath skill://testing-guidance/scripts/trials.py)" rules --rule <rule.md> --cases <suite.json>`
scores the suite's [`rule_cases`](skill://testing-guidance/references/cases.md#rule-cases)
with omp's matcher.
For live evidence, use [trigger replay](skill://evaluating-guidance/references/session-coordination.md#trigger-replay).

## Skills

[Discovery](omp://skills.md).

- **Description:** the agent uses the listed description to decide whether
  to read the skill. Name the requests that should load it, in their words,
  and the neighboring skill for near misses. Leave steps to the body, or
  agents act on the description alone.
- **Hidden** (`disable-model-invocation: true` or `hide: true`): only for
  procedures the user starts. A listed skill with paid steps asks before
  spending.
- **Body:** under 500 lines. Run bundled scripts as
  `python3 "$(realpath skill://<name>/scripts/<script>)"`.
- **Layout:** the root holds only `SKILL.md` and folders: `references/`
  (Markdown), `scripts/` (code), `assets/` (templates, data), `tests/`
  (test code and fixtures).

## Commands

[Dispatch and expansion](omp://slash-command-internals.md). Write a skill
instead when the procedure needs bundled files or the agent must reach it on
its own.

- The body renders as a template: an unclosed `{{` fails the command. Keep
  text containing `{{` (GitHub Actions, Jinja, Vue) in a file the body says
  to read. Only `{{ args | tojson }}` keeps a quoted argument with spaces
  apart from two arguments.
- Say what to do when an argument is empty, and end with the report format.
  A command wrapping a skill passes arguments and the output contract, not a
  copy of the procedure.

## Agents

`agents/<name>.md` holds a subagent's role, model, tools, boundaries and
output; task facts go in its assignment. See
[agent discovery](omp://task-agent-discovery.md).
