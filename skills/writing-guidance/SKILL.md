---
name: writing-guidance
description: Use when creating or changing an omp skill, rule, slash command, AGENTS.md or RULES.md.
---

# Writing guidance

The goal is guidance that makes agents act differently, and correctly, in the
situation it was written for, and nothing else: no line an agent would not
miss. Read [writing.md](writing.md) before drafting, and the file for the
kind you write: [skills.md](skills.md), [rules.md](rules.md) or
[commands.md](commands.md).

1. **Evidence.** Name the failure the guidance fixes, or the procedure to
   capture, with its source: session lines, the user's correction, the
   request. A procedure from this conversation comes from its transcript: the
   steps, commands, tools and corrections as they happened. Add guidance only
   for a failure seen twice, one costly failure (security, tenancy, money,
   data loss, irreversible operations), or a user request.
2. **Existing guidance.** Search the guidance that loads where the failure
   happened (`~/.omp/agent/`, the project's `.omp/`, every `AGENTS.md` on the
   path) for the topic. If something covers it, check whether it reached the
   deciding agent before the decision: `omp ttsr test` on the failing input
   shows whether a rule fires, and the session shows whether a skill body was
   read. If it arrived, decide whether it was wrong, unclear or ignored. Fix
   that one; a second home for the same topic splits the agent's attention.
   Then compare the intended behavior with all guidance that reaches the same
   agent at that decision: context files, user-level and triggered text
   included. On a contradiction, cite both lines; fix the text a verified
   policy or fact contradicts, report it when the other text is out of
   scope, and ask when the authority is unclear.
3. **Form.** Use the strongest fix that works: a check whose failure names the
   fix; a code change that removes the trap; guidance in the home
   [writing.md](writing.md) assigns; nothing, when agents already act right.
4. **Draft**, then reread it as an agent that never saw this conversation:
   the goal is clear, every step ends on something checkable, every name
   resolves, and no line restates what the environment shows. Asked only to
   shorten, apply the [shortening check](writing.md#each-line).
5. **Check** with the checks in the kind's file. Every path, command, link,
   `skill://` or `rule://` URL, skill, agent, tool and model the text names
   exists; the frontmatter is valid YAML (omp reads invalid YAML line by line
   and loses multi-line values). Before moving, renaming or deleting text,
   find what points to it (file names, `#heading` anchors, `skill://` and
   `rule://` names), repoint or remove each, and check every destination,
   anchors included. Leave a one-line pointer only where an agent still looks
   for it, never an alias under the old name.
6. **Report** what changed and why, the evidence (for existing guidance, what
   the delivery record showed, or that the cause is unknown), each
   contradiction found with both lines and which text now holds, or the
   choice left for the user, the checks and their results. For new or
   rewritten guidance that shapes behavior, recommend a trial with
   [testing-guidance](skill://testing-guidance) and run it only if the user
   approves its cost. Leave the changes uncommitted unless asked.

A changed skill body is read from disk on the next `skill://` read; a new
skill resolves through `skill://` at once. Descriptions in the skill list,
rules and commands change in the next session (`/new`).
