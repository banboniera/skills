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

Judge and fix every target per [evaluating-guidance](skill://evaluating-guidance).
Read user-level guidance (`~/.omp/agent/`) only to compare: report changes
to it unless the user asked for them.

## 1. Window and scope

From the project root:

```sh
S="$(realpath skill://evaluating-guidance/scripts/sessions.py)"
bundle="$(python3 "$S" scan --project "$PWD")"
python3 "$S" report "$bundle" --refs
```

Pass `--since` and `--until` to `scan` for supplied bounds. Use the manifest's
`sessions` map for packet paths and its `transcripts` list for coverage.
The report counts observed deliveries, reads and repeated instructions.
With `--refs`, each target lists its transcript paths with the cited lines
beside them. To review user-level guidance, pass `--project <dir>` for each
project whose sessions count.

Declare the review before gathering:

- **Full:** every target gets a verdict.
- **Incremental:** targets changed in the window
  (`git log --since=<start> --name-only -- <targets>` plus uncommitted
  changes), targets that describe code changed in the window, and targets the
  evidence implicates.

## 2. Gather evidence

Run read-only subagents in parallel, as many as the user asks for, from the
same starting commit. Give session analysts their packet paths; they may
have no shell or eval. Verify unverified leads before counting them.

1. **Sessions.** Give analysts the complete packet sets and the
   [focused passes](skill://evaluating-guidance/session-analysis.md#focused-passes);
   split the passes across analysts or have one run all four. Merge their
   entries per [Findings](skill://evaluating-guidance/session-analysis.md#findings).
   Before splitting a large review or after changing the passes, have two
   analysts label the same few sessions and settle disagreements from the
   transcripts. List sessions left unreviewed and do not record an
   incomplete window.
2. **Triggers.** Run each triggered rule's eval set `rule_cases` (free).
   Replay real edits ([session-analysis.md](skill://evaluating-guidance/session-analysis.md#trigger-replay))
   only for a rule whose delivery the sessions question, limited to the
   rule's paths and those sessions.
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
5. **Claim review** per evaluating-guidance for the targets the declared
   review covers, with sources for each verdict.

## 3. Decide and apply

Reports are claims. Before acting on a finding, open the transcript entries
behind it and check what each count counts; verify every entry behind a
count you report or a removal you make. Then fix per evaluating-guidance.
For code fixes, use one fixer subagent per code area; fixers change only
code and report guidance findings to you.

## 4. Report and record

Report per evaluating-guidance, with the window and the failure modes
as a table: mode, incidents and sessions, cause, one example (transcript and
line), action taken. Use `report "$bundle" --findings <file>` for counts.

When every session in the manifest was reviewed and every target the
declared review covers has a verdict, record the window:

```sh
python3 "$S" record "$bundle" --findings <file>
```

Otherwise do not record, and list what was left out.
