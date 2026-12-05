---
name: writing-guidance
description: Use when creating or changing an omp skill, rule, slash command, AGENTS.md or RULES.md.
---

# Writing guidance

Goal: guidance that makes agents act correctly in the situation it targets,
with no line an agent would not miss. Read [writing.md](writing.md) before
drafting, and the file for the kind you write: [skills.md](skills.md),
[rules.md](rules.md) or [commands.md](commands.md).

1. **Evidence.** Name the failure the guidance fixes, or the procedure to
   capture, with its source: session lines, the user's correction, the
   request. Take a procedure from this conversation from its transcript: the
   steps, commands, tools and corrections as they happened. Add guidance only
   for a failure seen twice, one costly failure (security, tenancy, money,
   data loss, irreversible operations), or a user request.
2. **Existing guidance.** Search the guidance that loads where the failure
   happened (`~/.omp/agent/`, the project's `.omp/`, every `AGENTS.md` on the
   path) for the topic. If something covers it, check whether it reached the
   deciding agent before the decision: `omp ttsr test` on the failing input
   shows whether a rule fires; the session shows whether a skill body was
   read. If it arrived, decide whether it was wrong, unclear or ignored, and
   fix that text instead of adding a second home. Then compare the intended
   behavior with all guidance that reaches the same agent at that decision,
   context files, user-level and triggered text included. On a contradiction,
   cite both lines; fix the text a verified policy or fact contradicts,
   report it when the other text is out of scope, and ask when the authority
   is unclear.
3. **Form.** Use the strongest fix that works: a check whose failure names the
   fix; a code change that removes the trap; guidance in the home
   [writing.md](writing.md#where-it-belongs) assigns; nothing, when agents
   already act right.
4. **Draft**, then reread it as an agent that never saw this conversation and
   fix what that agent could not follow. Asked only to shorten, apply the
   [shortening check](writing.md#each-line).
5. **Check** with the checks in the kind's file. Every path, command, link,
   `skill://` or `rule://` URL, skill, agent, tool and model the text names
   exists; the frontmatter is valid YAML. Before moving, renaming or deleting
   text, find what points to it (file names, `#heading` anchors, `skill://`
   and `rule://` names), repoint or remove each, and check every destination,
   anchors included. Leave a one-line pointer only where an agent still looks
   for it, never an alias under the old name.
6. **Measure.** For new or rewritten guidance that shapes behavior, write or
   extend its dev set and run the free dry run of
   [testing-guidance](skill://testing-guidance) as part of the change.
   Recommend the paid trial with its estimate and run it only if the user
   approves. For `RULES.md`, `AGENTS.md` or `WATCHDOG.md`, which `trial.py`
   cannot target, offer a micro-test or report the change unmeasured.
7. **Report** what changed and why; the evidence (for existing guidance, what
   the delivery record showed, or that the cause is unknown); each
   contradiction with both lines and which text now holds, or the choice left
   for the user; the checks and measurements with their results; and when the
   change reaches agents: a skill body, changed or new, on the next
   `skill://` read; descriptions in the skill list, rules and commands in the
   next session (`/new`). Leave the changes uncommitted unless asked.
