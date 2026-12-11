# Session coordination

Build the bundle, assign and merge findings, and tally failure modes. Finish
with a findings entry for every manifest session. Working alone, analyze
the packets yourself per [Session analysis](session-analysis.md).

## Window audit

A whole-window review runs these steps in order. Finish when every target
the declared review covers has a verdict backed by evidence, the supported
fixes are made and verified, and the window is recorded or the report says
why not. The coordinator decides and edits. Use as many analysts as the
user asks for; they gather evidence without editing.

1. **Read the request.** Take the review type (`full` or `incremental`), the
   window bounds, transcripts to exclude, targets to skip, and whether it is
   report-only. Report-only means no edits and no `record`.
2. **Scan** per [Scan](#scan), passing the bounds and exclusions. If the
   scan fails, do not assign or record it; report why.
3. **Declare the review** before assigning anyone: the manifest's `since`
   and `until`, the type, and the targets it covers. Targets are the
   project's context files, `RULES.md`, `WATCHDOG.*`, and the rules, skills,
   commands and agents under `.omp/`, minus those the user said to skip.
   Read user-level guidance (`~/.omp/agent/`) to compare; report changes to
   it unless the user asked for them. Use the requested type. Without one,
   run full when a scanned project's `previous_review` (keyed by project
   path) is null, or when the manifest's `omp_versions` or `models` include
   one that review's lists lack (an upgrade); when its lists are null, say
   the upgrade check is unknown and run full. Otherwise run incremental.
   - **Full:** every target.
   - **Incremental:** targets changed in the window
     (`git log --since=<since> --until=<until> --name-only -- <targets>`
     plus uncommitted changes), targets that describe code changed in the
     window, and targets the evidence implicates.
4. **Assign** sessions per [Assign](#assign). Give analysts the same starting
   revision; no fixes start while they gather evidence.
5. **Gather the other evidence** while the analysts read:
   - Score each triggered rule's suite `rule_cases` (free):
     `python3 "$(realpath skill://testing-guidance/scripts/trials.py)" rules --rule <rule.md> --cases <suite.json>`.
   - Run `python3 "$(realpath skill://writing-guidance/scripts/audit.py)"`.
     It lists always-loaded sizes and line-numbered leads: dangling paths,
     anchors and `skill://` or `rule://` names, and files beside a
     `SKILL.md`. Where the agents work, run
     `omp ttsr list --json`, `omp skill list --json` and `omp config get`.
     Check that every triggered rule and every skill is listed and that no
     two targets contradict each other or state the same fact. A lead is
     not a finding.
   - When the audit or the report points at lines in `AGENTS.md` or
     `RULES.md` that unrelated work may not need, propose a trial per
     [testing-guidance](skill://testing-guidance): unrelated work as
     `control` cases, the shipped file against the trimmed one. Run it only
     after the user approves its cases, model and cost cap.
6. **Merge and verify** the analysts' entries per [Merge findings](#merge-findings).
   Reports and entries are claims: open the transcript entries behind them
   before counting incidents or acting on a lead. Check what each count counts.
7. **Replay triggers** per [Trigger replay](#trigger-replay), only for a rule
   the transcript evidence puts in doubt.
8. **Decide and fix.** Give each covered target its verdicts per
   [evaluating-guidance](skill://evaluating-guidance) Audit, with sources.
   If report-only, skip fixes and Record. Otherwise follow its Fix section:
   settle scope, evidence and verification before editing or assigning fixes.
   For an approved code fix, use one fixer subagent per code area; fixers
   change only code and return guidance findings to you. Verify the final
   changes before Record.
9. **Record** only when the review is not report-only, the in-scope fixes
   are verified, every manifest session is `reviewed`, every declared
   target has a verdict, and the scan covered this one project with no
   `--exclude` and no `blocking` gaps:

   ```sh
   python3 "$S" record "$bundle" --findings "$findings"
   ```

   Use the command's result to distinguish a newly recorded window from
   one already covered or refused. It also refuses a gap after the last
   recorded review and an empty or future window; report its refusal as
   written. A review of user-level guidance across several projects never
   records: it did not review each project's own guidance. When you do not
   record, say why and list what was left out.
10. **Report** per [Report](#report).

## Scan

Choose the options first; pass only what the request supplies:

- `--since <ts>`, `--until <ts>`: the window bounds. Without `--since`, the
  window starts at the earliest last recorded review across the projects,
  counting a project without one as 14 days back; without `--until`, it
  ends now.
- `--project <dir>`, repeatable: the projects whose sessions count (default:
  the current directory). For a user-level review, one per project whose
  sessions count.
- `--exclude <glob>`, repeatable: transcripts the user excluded. Excluding
  them here keeps their text out of the bundle.

When the invoking session belongs to a scanned project: if it started inside
the window, the scan ends at its start, even before a supplied `--until`, and
names it in `live_cutoff`; if it started at or before the window's start, the
scan fails because no window remains, so stop and report that.

From the project root, put the chosen options in `opts` (empty for none):

```sh
S="$(realpath skill://evaluating-guidance/scripts/sessions.py)"
opts=()  # e.g. opts=(--since 2026-12-01 --exclude '*/scratch-*')
bundle="$(python3 "$S" scan "${opts[@]}")" && printf 'bundle: %s\n' "$bundle" &&
python3 "$S" report "$bundle" --refs
```

Keep the printed bundle path: later steps use `S` and `bundle` (and
`findings` from [Merge findings](#merge-findings)); set them again in each
shell call that needs them.

`manifest.json` holds each session's packet pages (`sessions[id].packets`,
relative to the bundle), the `transcripts` list that coverage is checked
against, the UTC window `[since, until)`, each project's `previous_review`
(null when none), the window's `omp_versions` and `models`, exclusions,
`blocking` gaps (incomplete transcripts, and sessions `omp gc --archive`
moved to `.jsonl.gz`, which the scan cannot read) and each transcript's gaps;
an omitted gap field means none of that kind. Report coverage only through
the manifest's `until`. `unknown_types` do not block, but the scan did not
read those records. `report` counts recorded deliveries and reads and lists
identical user prompts across sessions. These are leads, not proof that
guidance reached an agent or that a mistake occurred. `--refs` adds
transcript paths and lines for each guidance target.

## Assign

Before splitting a large review across analysts, or after changing the
passes, have two analysts label the same few sessions and settle their
disagreements from the transcripts.

Give each analyst the absolute paths of its packets, the bundle path, the
assigned passes (a whole window needs all four on every page; split them
across analysts or give one all four) and the full
`skill://evaluating-guidance/references/session-analysis.md` guide. Ask each
to return the pages it covered under each pass. Analysts may have no shell
or eval: if the transcript lacks the delivered text, supply the historical
text (`git show <rev>:<file>`); otherwise expect an `unknown` attribution
for that guidance.

## Merge findings

Merge entries by session and decision: overlapping passes, fork copies and
job notifications of one decision count once. Set a session's `reviewed`
true only when the merged entries cover every page under all four passes,
whatever each analyst reported: `record` trusts that flag and checks no page
or pass. Name each failure mode with one plain string ("starts services the
user said not to touch"). Save the merged `{"sessions": …}` object, in the
analysts' format, to a private file outside the repository
(`findings="$(mktemp -d)/findings.json"`), and list the sessions left
unreviewed.

## Trigger replay

If session evidence calls a rule's scope into question (a possible missed
or out-of-scope firing), replay the window's real `edit` and `write`
attempts from those sessions, limited to the rule's paths. Put the rule as it
was then into a temporary `rules/` directory outside the repository (the
cases hold session source text). Use `S` and `bundle` from [Scan](#scan).

```sh
tmp="$(mktemp -d)" && mkdir "$tmp/rules" &&
git show "<rev>:<rule path>" > "$tmp/rules/<name>.md" &&
python3 "$S" cases "$bundle" --session <id> --path '<scope glob>' --out "$tmp/cases.json" &&
python3 "$(realpath skill://testing-guidance/scripts/trials.py)" rules \
  --rule "$tmp/rules/<name>.md" --cases "$tmp/cases.json"
```

The replay runs only the installed omp matcher, which may differ from the
versions in the manifest's `omp_versions`: not the judge, live delivery,
`repeatMode` or compliance. `DIFF` compares single-file edits with an
`exact` live delivery. A case with no linked rule is unscored; one that
fires offline prints `UNSCORED FIRE: <transcript>:L<n> <path>`, a lead for
"never fired" to verify in the transcript. Exit 0 can mean nothing was
scored: report scored, unscored and disagreeing cases separately.

## Report

`python3 "$S" report "$bundle" --findings "$findings"` tallies the entries by
mode and attribution; it checks neither their evidence nor their coverage.
Report per [evaluating-guidance](skill://evaluating-guidance) Report, then
the window, the review type, whether it was recorded or why not, the
sessions and targets left out, and one row per failure mode: incidents,
distinct sessions (counted across its attributions, not summed), cause with
evidence, one example (transcript, line, quote), the guidance it points at
and the action taken.
