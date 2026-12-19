# Delivery in OMP

Choose the narrowest route that reaches the agent **before the decision**.
Check role, profile, working directory and tool access. For other harnesses,
verify their loading rules.

## Skills and commands

[Discovery](omp://skills.md) normally scans `skills/<name>/SKILL.md` under a
provider or `<name>/SKILL.md` under a custom root. Link or configure the
checkout's `skills/` directory. A checkout alone doesn't install skills.

- **Discovery:** use a visible description. `globs` and `alwaysApply` don't
  trigger skills. Check filters, collisions, namespaced aliases and provider
  metadata. With conventional providers, `hide: true` or
  `disable-model-invocation: true` hides the skill from the model's catalog
  but allows explicit access. `enabled: false` excludes the skill.
- **Explicit use:** `/skill:<name>` invokes a skill when skill commands are
  enabled. For arguments, use a [slash command](omp://slash-command-internals.md).
  `{{ args | tojson }}` preserves boundaries. Check built-in name collisions
  and test missing, quoted and multiple arguments. Keep literal templates
  in references. Pass inputs and expected outputs, not the procedure.

Keep only `SKILL.md` and folders at the skill root: `references/` for detail,
`scripts/` for helpers and `assets/` for data. Resolve links from the
containing file. Locate scripts in OMP bash with
`realpath skill://<name>/scripts/<file>`.

Put a lone test beside the file it tests; use `tests/` only for several
tests or where a loader would pick up the test, such as an OMP extensions
folder.

## Context and workers

Use [context files](omp://context-files.md) for project facts and short
“when X, open Y” pointers. `@` imports expand inline. Keep standing limits
in `RULES.md`. The nearest nonempty `.omp/` can hide outer context and rules
even when a file is missing. Keep project facts out of user-wide guidance.

Workers drop `AGENTS.md` files, not text imported elsewhere. They can receive
`RULES.md`. Put task facts in the assignment, recurring duties and outputs
in the [agent definition](omp://task-agent-discovery.md), and advisor checks
in `WATCHDOG.md`.

Check the worker's skill settings separately:

- `skills: []` leaves the worker's skill catalog empty. If you omit
  `skills`, the worker inherits the parent's skills.
- `autoloadSkills` uses the parent's full list. A worker can still receive
  an autoloaded skill outside its allowlist and read it via `skill://`
  without seeing it in the catalog. OMP ignores unknown autoload names.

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

1. **Structure:** choose the [audit](../scripts/audit.py) scope.
   Omit `--files` to find issues in other files, including broken
   references when moving, renaming or deleting files or headings.
   For a file-specific audit, pass exact checkout-relative guidance paths
   with `--files PATH ...`. Each selected file appears even without leads.
   Missing or unscanned paths are errors.

   Run the audit directly. `--root` sets the session directory. `--json`
   returns leads and estimated context sizes. A nonzero exit means the
   check failed; zero still requires reviewing the leads. The audit
   approximates frontmatter, aliases and context, not the live profile.
2. **Availability:** start a fresh session or worker in the intended directory.
   Run `omp skill list --json` or `omp ttsr list --json`. Check name, source,
   visibility, description, body and assets.
3. **Selection:** keep explicit-only workflows manual. Explicit invocation
   tests execution, not discovery. To test discovery, try a qualifying
   request and a near miss without naming the skill in either. Check
   permissions, timing and competitors before varying only the description.

   For rules, vary actor, path, tool and added text. This command tests
   one rule in isolation. It never calls the judge, so a rule with
   `question` reports no trigger even if its prefilter matches:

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
