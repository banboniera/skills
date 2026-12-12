# Delivery in OMP

Choose the narrowest route that reaches the agent **before the decision**.
Check role, profile, working directory and tool access. For other harnesses,
check their loading rules.

## Skills and commands

[Discovery](omp://skills.md) normally scans `skills/<name>/SKILL.md` under a
provider or `<name>/SKILL.md` under a custom root. Link or configure the
checkout's `skills/` directory. A checkout alone isn't an installation.

Keep only `SKILL.md` and folders at the skill root: `references/` for detail,
`scripts/` for helpers, `assets/` for data and `tests/` for helper tests.
Resolve links from the containing file. In OMP bash use
`realpath skill://<name>/scripts/<file>` for bundled scripts.

- **Discovery:** use a visible description. `globs` and `alwaysApply` don't
  trigger skills. Check filters, collisions, namespaced aliases and provider
  metadata. Conventional providers hide `hide: true` or
  `disable-model-invocation: true` from listings but allow explicit access.
  `enabled: false` excludes the skill.
- **Explicit use:** `/skill:<name>` invokes a skill when skill commands are
  enabled. For arguments, use a
  [slash command](omp://slash-command-internals.md). Check for built-in
  name collisions. Test missing, quoted and multiple arguments.
  `{{ args | tojson }}` preserves boundaries. Put literal template examples
  in references. Pass inputs and output requirements; don't copy procedures.

## Context and workers

Use [context files](omp://context-files.md) for project facts and short
“when X, open Y” pointers. `@` imports expand inline. Reserve sticky
`RULES.md` for short standing constraints. The nearest nonempty `.omp/` can
shadow outer context and rules even if a file is missing. Keep project-only
facts out of user guidance.

Workers drop `AGENTS.md` files, not text imported elsewhere. They can receive
`RULES.md`. Put task facts in the assignment, recurring duties and outputs
in the [agent definition](omp://task-agent-discovery.md), and advisor checks
in `WATCHDOG.md`.

Check `skills` and `autoloadSkills` separately. An empty allowlist removes
catalog access. Autoload uses the parent's list, so an unlisted skill may
still be injected and readable. Unknown autoload names are ignored.

## Rules

Check both [matching](omp://rulebook-matching-pipeline.md) and
[injection](omp://ttsr-injection-lifecycle.md).

- A description can advertise a `rule://` body. `globs` alone don't deliver
  it. Verify access to the body.
- Edit matchers see added text, not surrounding code. Cover equivalent
  workarounds, other tools and near misses. Lead with the remedy.
- `question` runs after output, not in the offline matcher. With
  `interruptMode: never`, the reminder follows the call. Even `always`
  can't enforce every retry. Don't rely on reminders to block actions.

## Probes

Get approval before paid probes. Use `/bench` for comparisons.

1. **Structure:** run the [audit](../scripts/audit.py) in the project.
   `--root` sets the session directory; the scan covers its checkout.
   `--json` shows per-file leads and estimated context sizes. Inspect even
   on exit zero. The scan approximates frontmatter, aliases and context;
   it can't verify the live profile.
2. **Availability:** run `omp skill list --json` or `omp ttsr list --json`
   from the intended directory. Check name, source, visibility, description,
   body and assets. Use a fresh session or worker after changes.
3. **Selection:** try natural phrasing without naming the skill, then a
   competing task with similar wording. Explicit invocation tests the body,
   not discovery. For rules, vary actor, path, tool and added text across
   matches and near misses:

   ```sh
   omp ttsr test --rule "$file" --source tool --tool edit \
     --path "$path" --agent "$name" "$added_text"
   ```

   This isolates one rule, not its interaction with others.
4. **Receipt and behavior:** find the required text in the deciding agent's
   trace after any reset and before the first consequential action. A parent
   read, incomplete excerpt, late reminder or listing doesn't count. Check
   attempts too: a blocked call can leave a clean diff. Verify permitted
   work still proceeds. Missing evidence means unknown. For disputed cases,
   use [harness-review](skill://harness-review).
