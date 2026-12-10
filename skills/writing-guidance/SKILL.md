---
name: writing-guidance
description: "Use when creating, pruning or moving agent guidance: AGENTS.md, RULES.md, rules, skills, commands."
---

# Writing guidance

Goal: every line is true, rests on its authority, and sits in the one home
that reaches the agents who need it before they decide; nothing else stays.
Read [writing.md](writing.md) first, and the file for the kind you write:
[skills.md](skills.md), [rules.md](rules.md) or [commands.md](commands.md).

1. **Evidence.** Name the failure the guidance fixes, or the procedure to
   capture, with its source: session lines, the user's correction, the
   request. Take a procedure from the transcript as it happened. Add guidance
   only for a failure seen twice, one costly failure (security, tenancy,
   money, data loss, irreversible operations) or a user request.
2. **Existing guidance.** Search what loads where the failure happened
   (`~/.omp/agent/`, the project's `.omp/`, context files on the path,
   imports, the worker's assignment). When the cause of a failure is unknown,
   trace it per [evaluating-guidance](skill://evaluating-guidance) first. If
   something covers the topic, check whether it reached the deciding agent
   before the decision: `omp ttsr test` shows a rule match, the session shows
   delivery and reads. If it arrived, fix the text that was wrong or unclear
   instead of adding a second home. On a contradiction, cite both lines; fix
   the one a verified policy or fact contradicts, report it when out of
   scope, ask when authority is unclear.
3. **Prune and place.** Apply [Where it belongs](writing.md#where-it-belongs)
   to every fact in scope. Prefer a check whose failure names the fix, or a
   code change that removes the trap, over prose; write nothing when agents
   already act right. When the user names the home ("add to AGENTS.md"),
   write it there and recommend the better home in the report.
   - **Cleanup or rewrite** ("remove what isn't needed", "rewrite from
     scratch"): list the decisions agents get wrong without guidance, from
     the project's code, checks, policy and incidents. Then split the old file
     into facts and record each one's verdict (keep, correct, move to a named
     home, delete with the reason, ask the user) and evidence. Write the
     destinations first, then the target from the facts that stay, under
     headings chosen for them.
   - **Shorten only:** apply the [shortening check](writing.md#each-line);
     report placement defects without fixing them.
   - **"Why is X here?":** answer with its verdict and home; change nothing
     until asked.
4. **Draft**, then reread it as an agent that never saw this conversation and
   fix what it could not follow. Check every fact, permission and reason per
   [Facts and authority](writing.md#facts-and-authority).
5. **Check** with the kind's checks and
   `python3 "$(realpath skill://writing-guidance/scripts/audit.py)"` from the
   project root; resolve or justify each lead. Every path, command, link,
   `skill://` or `rule://` URL, skill, agent, tool and model named exists;
   frontmatter is valid YAML. Before moving, renaming or deleting text, search
   guidance, docs, code comments, tests, scripts and eval sets for its file
   name, `#anchor`s, its heading named in prose, its `skill://`/`rule://` name
   and a distinctive phrase; repoint or remove each hit and check the
   destinations. A test or eval pinning a heading or sentence moves with the
   text; it is never a reason to keep it. Leave a one-line pointer only where
   agents still look, never an alias. After reversing a policy or correcting a
   fact, find every eval case that encodes the old one: run
   `python3 "$(realpath skill://testing-guidance/scripts/sweep.py)" --root . --old '<regex>'`
   with an `--old` for each wording of the old policy (prompt, expectation,
   check), then rewrite each dev-set hit with the change and rerun until no
   dev-set hit remains. Never edit a held-out batch (`heldout-<K>/`); report
   its hits to the user ([Policy changes](skill://testing-guidance/evals.md#criteria)).
6. **Measure.** For guidance that shapes behavior, extend its dev set and run
   the free dry run of [testing-guidance](skill://testing-guidance).
   Recommend a paid trial with its estimate; run it only with approval.
   Context files (`AGENTS.md`, `CLAUDE.md`, `RULES.md`) use its context
   target and
   [placement run](skill://testing-guidance/micro-tests.md#placement-of-always-loaded-guidance);
   `WATCHDOG.md` gets a dry run only.
7. **Report** what changed and why; for a cleanup, each fact's verdict, home,
   evidence, and the size before and after; each contradiction and which text
   holds; each permission written with the user's words it rests on; checks
   and measurements with results; and when it reaches agents: a skill body on
   the next read, descriptions, rules and commands in the next session, a
   worker at its next spawn. Leave changes uncommitted unless asked.
