---
name: writing-guidance
description: "Use when asked to create, fix, shorten, restructure or move agent guidance (AGENTS.md, CLAUDE.md, RULES.md, rules, skills, commands) or to make a correction stick for future agents. Not for only explaining why guidance failed (evaluating-guidance) or for trials (testing-guidance)."
---

# Writing guidance

Change what a future agent decides, using the narrowest home that reaches it
before the decision; writing nothing is a valid result. Keep three claims
apart until each is checked: the file is valid, it reaches the deciding
agent in time, and the agent then acts correctly.

Read [writing.md](references/writing.md) first. Read
[omp-delivery.md](references/omp-delivery.md) before creating or changing a
context file, rule, skill, command or agent, or changing who receives
guidance, when, or how it is invoked.

For “Why is X here?” or another assessment-only request, answer with the
verdict, evidence and home per
[evaluating-guidance](skill://evaluating-guidance)'s Audit. Do not edit.

1. **Evidence.** Name the decision: the agent that makes it, when, the
   desired action, and a nearby case where the guidance must not apply.
   Cite the failure or observed procedure from the transcript, user
   correction or request. Add guidance only for a failure seen twice, one
   costly failure (security, tenancy, money, data loss, irreversible
   operations), or a user request.
2. **Existing guidance.** Search what loads where the decision happens
   (`~/.omp/agent/`, the project's `.omp/`, context files on the path,
   imports, the worker's assignment). If the target is a synced or generated
   copy, change its source. When the cause of a failure is unknown, trace it
   with evaluating-guidance's Scope and Audit, without entering its Fix
   section. If something covers the topic, check with the
   [probes](references/omp-delivery.md#probes) whether it reached the
   deciding agent before the decision; if it did, plan to correct it in
   place. Cite both sides of any contradiction and name the verified fact or
   policy that rules one out. Report out-of-scope fixes; ask if authority is
   unclear. Do not edit yet.
3. **Plan before editing.** Settle what can change and whose approval is
   needed. List the checks that will prove the final state and record what
   the change must preserve: for a cleanup, move or rewrite, the commands,
   paths, conditions, exceptions, approval and safety gates, audiences and
   entry points the text carries, and its starting size.
   - **Shorten only** (“trim”, “tighten”): use the
     [shortening check](references/writing.md#each-line). Report placement
     defects without fixing them.
   - **Cleanup or rewrite** (“remove what isn't needed”, “fix the order”):
     identify ordering fixes first per [Procedures](references/writing.md#procedures).
     Use code, checks, policy and incidents to decide what to keep, correct,
     move, drop or ask about. Plan a rewrite if the outline gets in the way.
     If nothing needs changing, say why.

   Use [Where it belongs](references/writing.md#where-it-belongs) for placement.
   Prefer a check whose failure names the fix or a code change that removes
   the trap. If the user names the home, use it and report a better home if
   one exists. Before moving, renaming or deleting text, search guidance,
   docs, code comments, tests, scripts and dev evals for its filename, anchors,
   headings, `skill://` or `rule://` name, and a distinctive phrase.

   For a policy reversal or factual correction, search each old phrase
   literally. For dev cases, run:

   ```sh
   rg --hidden --no-ignore -nF -g '!**/confirm-*/**' -- '<old wording>' \
     .omp/evals
   ```

   For confirmation batches use `-lF -g '**/confirm-*/**'`
   instead: report matching filenames without opening, printing or editing
   their contents.

   Before editing behavior-shaping guidance, record the shipped revision,
   contract, comparison arms and any baseline the edit would invalidate.
   Follow [testing-guidance](skill://testing-guidance) for dev cases and
   approval before paid authoring. Check the candidate after it exists.
4. **Draft.** Apply ordering fixes before cutting and clarifying text.
   Write the replacement text at its destination before removing the
   original. Update the references found in step 3, including tests and
   dev evals that pin the old text, and confirm each check still exercises the
   moved text rather than passing on nothing. Leave a one-line pointer only
   where agents still look, never an alias. Check every fact, permission and
   reason per [Facts and authority](references/writing.md#facts-and-authority).
   Reread the draft as an agent who never saw this conversation. Walk the
   normal path, stops, exceptions and handoffs. Fix missing inputs and unsafe
   ordering. Confirm that everything recorded in step 3 survives in the
   draft or at its destination. Rerun any sweep and resolve remaining
   dev-set hits.
5. **Check** the file and its delivery:
   - Run the kind's checks in [omp-delivery.md](references/omp-delivery.md)
     and `python3 "$(realpath skill://writing-guidance/scripts/audit.py)"`
     from the project root. It lists always-loaded sizes, dangling paths,
     anchors and `skill://` or `rule://` names, and files beside a
     `SKILL.md`; resolve or justify each lead. Validate YAML frontmatter and
     verify every named path, command, link, URL, skill, agent, tool and model.
   - Run the [probes](references/omp-delivery.md#probes) from the deciding
     agent's working directory and role. A listing proves discovery, not
     arrival; say which one you observed.
6. **Measure.** For behavior-shaping guidance, run the final free `check`
   per testing-guidance. For lines moved out of `AGENTS.md` or `RULES.md`,
   plan a trial of `old=<rev>` against `with` whose `control` cases are
   unrelated work and whose `target` cases need the moved fact; that paid
   run needs its own approval of cases, model and cap. A
   baseline that passes without the text supports proposing a cut, never
   dropping a requirement the user set. Report which measurements did not
   run and why.
7. **Report** what changed and why; for a cleanup, each fact's verdict, home,
   evidence, and the size before and after; each contradiction and which text
   holds; each permission written with the user's words it rests on; checks
   and measurements with results, and which of the three claims each
   supports; and when it reaches agents: a skill body on the next read,
   descriptions, rules and commands in the next session, a worker at its
   next spawn. Leave changes uncommitted unless asked.
