# Delivery in OMP

Check the agent's role, profile, working directory and tool access. Choose the
narrowest route that reaches the agent **before the decision**. For other
harnesses, verify their loading rules.

## Skills and commands

[Discovery](omp://skills.md) normally scans `skills/<name>/SKILL.md` under a
provider or `<name>/SKILL.md` under a custom root. Link or configure the
checkout's `skills/` directory. A checkout alone doesn't install skills.

- **Discovery:** use a visible description. `globs` and `alwaysApply` don't
  trigger skills. Check filters, collisions, namespaced aliases and provider
  metadata. With conventional providers, `hide: true` or
  `disable-model-invocation: true` hides the skill from the model's catalog but
  allows explicit access. `enabled: false` excludes the skill.
- **Explicit use:** when skill commands are enabled, `/skill:<name>` invokes the
  skill.
- **Arguments:** use a [slash command](omp://slash-command-internals.md). Check
  for built-in name collisions. Pass inputs and expected outputs, not the
  procedure. `{{ args | tojson }}` preserves argument boundaries. Keep literal
  templates in references. Test missing, quoted and multiple arguments.

### Skill layout and tests

Keep only `SKILL.md` and folders at the skill root: `references/` for detail,
`scripts/` for helpers and `assets/` for data. Resolve links from the containing
file. Locate scripts in OMP bash with `realpath skill://<name>/scripts/<file>`.

Use `tests/` only for several tests or when a loader would pick up the test, as
in an OMP extensions folder. Otherwise, put a lone test beside the file it
tests.

## Context and workers

Use [context files](omp://context-files.md) for project facts and short “when X,
open Y” pointers. Keep project facts out of user-wide guidance. `@` imports
expand inline. Keep standing limits in `RULES.md`. The nearest nonempty `.omp/`
can hide outer context and rules even if it lacks the requested file.

Workers exclude `AGENTS.md` files from their context, but the same text can
still reach them through imports elsewhere. Workers can receive `RULES.md`. Put
task facts in the assignment, recurring duties and outputs in the
[agent definition](omp://task-agent-discovery.md), and advisor checks in
`WATCHDOG.md`.

Check the worker's skill catalog and autoloads separately:

- `skills: []` leaves the worker's skill catalog empty. If you omit `skills`,
  the worker inherits the parent's skills.
- `autoloadSkills` uses the parent's full skill list. A worker can receive an
  autoloaded skill outside its allowlist and read it via `skill://` even if the
  catalog omits it. OMP ignores unknown autoload names.

## Rules

Check [matching](omp://rulebook-matching-pipeline.md) separately from
[injection](omp://ttsr-injection-lifecycle.md).

- A description can advertise a `rule://` body. `globs` alone don't deliver it.
  Verify the agent can read it.
- Edit matchers see added text, not surrounding code. Cover equivalent
  workarounds, other tools and near misses. Lead with the remedy.
- `question` runs after output, not in the offline matcher. With
  `interruptMode: never`, the reminder follows the call. Even `always` can't
  stop every retry. Don't rely on reminders to block actions.

## Probes

1. **Structure:** [run the audit](../SKILL.md#verify-and-report). `--root` sets
   the session directory. `--json` returns leads and estimated context sizes.
   `--files` includes clean files and rejects missing or unscanned paths. The
   [audit](../scripts/audit.ts) approximates frontmatter, aliases and context,
   not the live profile.

2. **Availability:** start a fresh session or worker in the intended directory.
   Run `omp skill list --json` for skills or `omp ttsr list --json` for rules.
   Check the name, source, visibility, description, body and assets.

3. **Selection:**

   - **Skills:** keep explicit-only workflows manual. Explicit invocation tests
     execution, not discovery. To test discovery, try a qualifying request and a
     near miss without naming the skill in either. Check permissions, timing and
     competitors before varying only the description.
   - **Rules:** vary actor, path, tool and added text. This command tests one
     rule in isolation. It never calls the judge, so a rule with `question`
     reports no trigger even if its prefilter matches:

     ```sh
     omp ttsr test --rule "$file" --source tool --tool edit \
       --path "$path" --agent "$name" "$added_text"
     ```

4. **Delivery and behavior:** find the instructions in the deciding agent's
   trace after resets and before the first consequential action. A listing,
   excerpt or late reminder doesn't prove delivery. Neither does a parent agent
   reading the instructions. Check attempts, not just the diff. Verify permitted
   work still proceeds. If evidence is missing, report the result as unknown.

If the agent ignored instructions it received in time, check conflicts, handoffs
and tool access. If following the instructions didn't help, reconsider the
procedure or test what happens without it. For disputes, use
[harness-review](skill://harness-review).
