---
description: Review this project's agent guidance against what agents did since the last review, and fix what the evidence supports.
argument-hint: "[full|incremental] [since YYYY-MM-DD] [until YYYY-MM-DD] [instructions]"
---

# Guidance audit

Review this project's guidance (context files, `RULES.md`, `WATCHDOG.*`, and
the rules, skills, commands and agents under `.omp/` and `~/.omp/agent/`)
against what agents did in the window. Done when every target the declared
review covers has a verdict backed by its evidence, the changes that evidence
supports are made and verified, and the window is recorded or the report says
why not. You decide and edit; subagents gather evidence read-only.

Arguments: $ARGUMENTS

Read the arguments for the review type, the window and any instruction
("report only", "skip X"). Without a window, the window starts where the last
recorded review ended. Without a type, run a full review when no window is
recorded, after a model or omp upgrade, or when asked; otherwise incremental.
An instruction to report only means no edits.

Judge every claim with [evaluating-guidance](skill://evaluating-guidance)
step 3 and fix with its step 4. Read user-level guidance (`~/.omp/agent/`)
only to compare: report changes to it unless the user asked for them.

## 1. Window and scope

From the project root:

```sh
S="$(realpath skill://evaluating-guidance/scripts/sessions.py)"
python3 "$S" --since <start> --until <end>
python3 "$S" index --project "$PWD" --since <start> --until <end>
python3 "$S" report
```

The first command writes the digests; `index` and `report` count
deliveries, reads and repeated corrections per rule and skill and list
guidance with no observed activity. To review user-level guidance, run them
in the repository that owns it with `--project <dir>` for each project whose
sessions count.

Declare the review before gathering:

- **Full:** every target gets a verdict.
- **Incremental:** targets changed in the window
  (`git log --since=<start> --name-only -- <targets>` plus uncommitted
  changes), targets that describe code changed in the window, and targets the
  evidence implicates.

## 2. Gather evidence

Run read-only subagents in parallel, as many as the user asks for, all with
the same digest directory and starting commit. Subagents may have no shell or
eval: give analysts their digest and `.events.jsonl` paths and the auditor the
command output it needs. Verify yourself any lead reported as unverified
before counting it.

1. **Sessions.** Split the digests across analysts, about 1,500 digest lines
   each; each follows
   [session-analysis.md](skill://evaluating-guidance/session-analysis.md).
   Analyse every session; list any that cannot be, and then do not record the
   window.
2. **Triggers.** Run each triggered rule's eval set `rule_cases` (free).
   Replay real edits (evaluating-guidance step 2.3) only for a rule whose
   delivery the sessions question: a task it governs where it never fired, or
   a firing on unrelated work. Limit the replay to the rule's paths and those
   sessions.
3. **Audit** all targets:

   ```sh
   python3 "$(realpath skill://writing-guidance/scripts/audit.py)"
   ```

   It lists sizes and line-numbered leads: facts in always-loaded files with a
   narrower home, unsourced claims of outside authority, harness claims,
   permissions to trace, dangling references, time-relative words, and eval
   sets naming text no guidance holds. Add from `omp ttsr list --json`,
   `omp skill list --json` and `omp config get` run where the agents work:
   every rule with a trigger and every skill is listed, and no two targets
   contradict each other or state the same fact. Each lead is a candidate, not
   a finding.
4. **Placement** of `AGENTS.md` and `RULES.md`, when the audit or the report
   points at lines unrelated work may not need: print the plan with
   `python3 "$(realpath skill://testing-guidance/scripts/placement.py)" <file> --from-git 10 --model <provider/id>`
   and run it only with the user's approval of tasks, model and cost cap.
5. **Claim review:** evaluating-guidance step 3 for the targets the declared
   review covers, with sources for each verdict.

## 3. Decide and apply

Reports are claims. Before acting on a finding, open the transcript entries
behind it and check what each count counts; verify every entry behind a
count you report or a removal you make. Then fix per evaluating-guidance
steps 4 and 5. For code fixes, use one fixer subagent per code area; fixers
change only code and report guidance findings to you. After reversing a
policy, run
`python3 "$(realpath skill://testing-guidance/scripts/sweep.py)" --root . --old '<old policy regex>'`
and handle each hit per its batch status.

## 4. Report and record

Report per evaluating-guidance step 6, with the window and the failure modes
as a table: mode, incidents and sessions, cause, one example (digest and
line), action taken.

When every session in the index was analysed and every target the declared
review covers has a verdict, record the window:

```sh
python3 "$(realpath skill://evaluating-guidance/scripts/sessions.py)" record <digest dir>
```

Otherwise do not record, and list what was left out.
