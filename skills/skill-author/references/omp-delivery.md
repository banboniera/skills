# Delivery in OMP

Choose the narrowest route that reaches the agent **before the decision**.
Check role, profile, working directory and tool access. For other harnesses,
verify their loading rules.

## Skills and commands

[Discovery](omp://skills.md) normally scans `skills/<name>/SKILL.md` under a
provider or `<name>/SKILL.md` under a custom root. Link or configure the
checkout's `skills/` directory. A checkout alone doesn't install skills.

Keep only `SKILL.md` and folders at the skill root: `references/` for detail,
`scripts/` for helpers and `assets/` for data. Put a lone test beside the
file it tests; use `tests/` only for several tests or where a loader would
pick up the test, such as an OMP extensions folder. Resolve links from the
containing file. Locate scripts in OMP bash with
`realpath skill://<name>/scripts/<file>`.

- **Discovery:** use a visible description. `globs` and `alwaysApply` don't
  trigger skills. Check filters, collisions, namespaced aliases and provider
  metadata. Conventional providers hide `hide: true` or
  `disable-model-invocation: true` from listings but allow explicit access.
  `enabled: false` excludes the skill.
- **Explicit use:** `/skill:<name>` invokes a skill when skill commands are
  enabled. For arguments, use a [slash command](omp://slash-command-internals.md).
  `{{ args | tojson }}` preserves boundaries. Check built-in name collisions
  and test missing, quoted and multiple arguments. Keep literal templates
  in references. Pass inputs and expected outputs, not the procedure.

## Context and workers

Use [context files](omp://context-files.md) for project facts and short
“when X, open Y” pointers. `@` imports expand inline. Keep standing limits
in `RULES.md`. The nearest nonempty `.omp/` can hide outer context and rules
even when a file is missing. Keep project facts out of user-wide guidance.

Workers drop `AGENTS.md` files, not text imported elsewhere. They can receive
`RULES.md`. Put task facts in the assignment, recurring duties and outputs
in the [agent definition](omp://task-agent-discovery.md), and advisor checks
in `WATCHDOG.md`.

Check `skills` and `autoloadSkills` separately. An empty allowlist removes
catalog access. Autoload uses the parent's list, so workers may still receive
and read an unlisted skill. OMP ignores unknown autoload names.

## Rules

Check [matching](omp://rulebook-matching-pipeline.md) separately from
[injection](omp://ttsr-injection-lifecycle.md).

- A description can advertise a `rule://` body. `globs` alone don't deliver
  it. Verify the agent can read it.
- Edit matchers see added text, not surrounding code. Cover equivalent
  workarounds, other tools and near misses. Lead with the remedy.
- `question` runs after output, not in the offline matcher. With
  `interruptMode: never`, the reminder follows the call. Even `always`
  can't stop every retry. Don't rely on reminders to block actions.

## Probes

Get approval before paid probes. Use `/bench` for comparisons.

1. **Structure:** run the [audit](../scripts/audit.py) directly. A nonzero
   exit means the check failed; zero still requires reviewing the leads.
   `--root` sets the session directory. `--json` returns leads and estimated
   context sizes. The audit approximates frontmatter, aliases and context,
   not the live profile.

   Use `--files PATH ...` for exact checkout-relative guidance paths.
   Each selected file appears in the report even without leads. Missing or
   unscanned paths are errors. Omit `--files` to find issues in other files,
   such as links to a renamed heading.
2. **Availability:** start a fresh session or worker in the intended directory.
   Run `omp skill list --json` or `omp ttsr list --json`. Check name, source,
   visibility, description, body and assets.
3. **Selection:** try an unnamed request and a near miss. Explicit invocation
   tests execution, not discovery. Check permissions, timing and competitors
   before varying only the description. Keep explicit-only workflows manual.

   For rules, vary actor, path, tool and added text. This tests one rule,
   not interactions:

   ```sh
   omp ttsr test --rule "$file" --source tool --tool edit \
     --path "$path" --agent "$name" "$added_text"
   ```

4. **Delivery and behavior:** find the text in the deciding agent's trace
   after resets and before the first consequential action. A parent read,
   excerpt, late reminder or listing doesn't count. Check attempts, not just
   the diff. Verify permitted work still proceeds. Missing evidence is unknown.

If timely instructions went ignored, check conflicts, handoffs and tool
access. If following them didn't help, reconsider the procedure or test
removal. For disputes, use [harness-review](skill://harness-review).
