---
name: evaluating-guidance
description: "Use to audit named omp guidance or a repeated agent mistake: right, needed here, delivered? Not trials."
---

# Evaluating guidance

Goal: every target in scope has a verdict backed by the evidence that decides
it, and only the changes that evidence supports are made and verified. Use it
for named targets (a rule, skill, command, agent or context file), one claim
or finding, or a repeated mistake. A whole-project periodic review is the
user's `/guidance-audit` command; suggest it when asked for one.

**Targets:** the context files in omp://context-files.md (`AGENTS.md`,
`CLAUDE.md`), and under `.omp/` and `~/.omp/agent/`: `RULES.md`, `WATCHDOG.*`,
`rules/`, `skills/`, `commands/`, `agents/`, `extensions/`. `realpath` shows
the repository that owns a symlink; `omp ttsr list --json` and
`omp skill list --json`, run where the agents work, show what is discovered,
not what was delivered.

**Permissions:** edit guidance unless the request asks only for an
assessment. From a project, report user-level guidance instead of changing
it, unless asked. Change code, contracts, settings or another repository only
when the request covers them. Ask before spending money on judge probes,
placement runs or trials.

## Steps

1. **Baseline.** Record the starting commit and uncommitted changes, the omp
   version, and which agents (main session, subagents) and directories each
   target serves.
2. **Evidence, cheapest first.** Stop when more cannot change a verdict.
   1. **Static:** the target, what loads it (trigger, description, index
      entry), the code and configs it describes, primary docs for its
      premise, and `python3 "$(realpath skill://writing-guidance/scripts/audit.py)"`
      for its leads.
   2. **Sessions:** digest them and read them per
      [session-analysis.md](session-analysis.md):

      ```sh
      python3 "$(realpath skill://evaluating-guidance/scripts/sessions.py)" \
        --project <dir> --since <YYYY-MM-DD> --match '<target, task or path words>'
      ```

      Match the tasks and paths the target governs, not only its name:
      sessions where it applied and never appeared are the evidence for "not
      delivered".
   3. **Triggers:** replay the window's real edits in the rule's file scope
      against the rule's version from that window (`git show <rev>:<rule.md>`
      into a temporary `rules/` directory):

      ```sh
      cases="$(mktemp -d)/cases.json"  # outside the repo: it holds session source text
      python3 "$(realpath skill://evaluating-guidance/scripts/sessions.py)" cases \
        --project <dir> --since <YYYY-MM-DD> --path '<scope glob>' --out "$cases"
      python3 "$(realpath skill://testing-guidance/scripts/trial.py)" rules \
        --target <rules/name.md> --evals "$cases"
      ```

      Read the transcript behind each `DIFF` line before calling it a trigger
      defect: a rule delivered earlier in the same session is usually held
      back by its `repeatMode`.
   4. **With approval:** a judge probe on the exact per-file payload, a
      placement run, or a trial per [testing-guidance](skill://testing-guidance).
3. **Judge each claim** and record:
   - the claim and its authority (the user's policy or a technical fact);
   - **Correct?** against code, tests and primary sources; a permission or
     gate against the user's words; a reason claiming outside authority
     against its source
     ([Facts and authority](skill://writing-guidance/writing.md#facts-and-authority));
   - **Reaches?** the agent that makes the decision, before it makes it;
   - **Placed?** every agent the target reaches needs it before a narrower
     home would reach that agent
     ([Where it belongs](skill://writing-guidance/writing.md#where-it-belongs));
     otherwise name that home;
   - **Needed?** what else covers the same agent, timing and exceptions;
   - **Consistent?** with all guidance that reaches the same agent at the
     same decision, user-level included; on a contradiction, act per
     [writing-guidance](skill://writing-guidance) step 2;
   - **Better?** a check that makes the mistake impossible, a home that
     reaches the agent earlier, clearer words;
   - one disposition: keep, correct, move (to the home named), replace with a
     check, remove, add, ask the user, or insufficient evidence.

   Remove text that does no work without replacing it. Remove or move a
   needed claim only when another home or check covers the agents who make
   that decision, at that decision, with its exceptions; a narrower home that
   reaches them suffices. A check that reports after the action does not
   replace guidance needed before it, and no observed failure is no evidence
   that a claim is unneeded. Judge a batch of removals and moves against what
   remains after all of them. For wrong guidance, list the code built under
   it; fix that code only when the intended behavior and the permission are
   established, otherwise report it.
4. **Fix** per writing-guidance steps 3 to 5. Land a check before deleting the
   prose it replaces; give each code fix a test that proves the correct
   behavior. Turn each confirmed behavior failure into a case of the target's
   eval set ([evals.md](skill://testing-guidance/evals.md)): a `challenge`
   with its `origin`, a boundary pair when the right move was to stop, ask or
   change nothing, or a `rule_cases` entry for a triggered rule. When the
   request is only an assessment, or the eval set is out of scope, propose
   those cases instead.
5. **Verify** every changed target with the writing-guidance checks, and the
   project's checks on changed code, once on the final tree. A changed trigger
   fires on the cases it missed and stays quiet on its near misses. A behavior
   change that still needs measuring follows testing-guidance.
6. **Report.** Lead with the result. Then:
   - one row per target in scope: verdict, action taken, the evidence for
     each of Correct, Reaches, Placed, Needed and Consistent (the code or
     source checked, the delivery or read records, what else covers it), and
     what remains uncertain; "not reviewed" with the reason;
   - for each changed trigger, the replayed edits it missed and its near
     misses, each cited, with the old and the new verdict;
   - explicit answers to "remove anything?" and "add anything?";
   - contradictions: each pair of conflicting texts (file and line), which one
     now holds and why, and those left for the user because their policy
     decides; "none found" with the scope searched;
   - coverage: targets reviewed of all, sessions analysed of those found;
   - code fixes with their tests, findings not acted on with the reason, and
     the checks with their results;
   - what you cleaned up: services and worktrees you started, digests, trial
     output.

   Cite every delivery, read and incident you count by digest file and line,
   and every replayed edit by its transcript and line; past a few, put them in
   a linked evidence file and keep totals and the deciding examples in the
   report. Deliveries, deliberate reads and need are separate claims. A number
   for what a change would have caught needs a replay; otherwise call it an
   estimate. Leave the changes uncommitted unless the user asks for a commit.
