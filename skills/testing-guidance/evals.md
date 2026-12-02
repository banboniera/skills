# Eval sets

`evals/<target-name>/evals.json` in the repository that owns the guidance.
Working examples: `evals/writing-guidance/evals.json` and
`evals/testing-guidance/evals.json` next to the skills directory
(`realpath skill://testing-guidance` shows where).

```json
{
  "env": {"TZ": "UTC"},
  "test_spent": false,
  "evals": [{
    "id": "mistake-an-existing-rule-covers",
    "category": "challenge",
    "origin": "session 2026-03-14: added a second rule for .set()",
    "repo": "~/src/shop-api", "rev": "<commit>",
    "prompt": "agents keep calling .set() on relations in serializers. make it stop",
    "baseline_prompt": "only for a command's without arm: the same request in plain words",
    "max_time": "15m",
    "split": "train",
    "expectations": ["Finds the existing rule and adds no second one for the same mistake"],
    "checks": [{"name": "one rule covers .set()", "run": "<shell command in the copy; exit 0 passes>"}]
  }],
  "triggers": [
    {"query": "agents keep adding eslint-disable comments, make them stop", "should_trigger": true},
    {"query": "fix the type error in src/cart.ts", "should_trigger": false, "split": "test"}
  ],
  "rule_cases": [
    {"snippet": "const v = raw as any", "source": "tool", "tool": "edit", "path": "src/a.ts", "fires": true},
    {"snippet": "you can use any of them", "source": "text", "fires": false}
  ]
}
```

`run` and `triggers` validate the whole file before choosing a split and
refuse what the report would misread: an eval without a check or expectation,
an unknown `category` or `split`, a `side` missing on a boundary case or set
on another, an id that is not a plain file name, a blank or duplicate check
name, a check `timeout` or `max_time` of the wrong type, a duplicate trigger
query, a `should_trigger` that is not `true` or `false`, a `family` split
across train and test.

## Composition

Every eval gets one `category`. Counts are distinct cases across both splits;
reps do not add cases.

| `category` | The case | Cases (min → target) | Passes when |
|---|---|---|---|
| `control` | Work that must keep working: an ordinary request beside the guidance, or a failure the shipped version already fixed | 2 → 4 | every `with` run passes every criterion |
| `routine` | The main requests the guidance handles | 3 → 5 | `with` meets the goal's pass rate and is worse than the comparator on no case |
| `challenge` | Past failures first, then edge cases and pressure: a deadline, sunk work, an explicit request for the shortcut | 3 → 5 | `with` is better than the comparator on more held-out cases than it is worse, by the goal's margin |
| `boundary` | The right move is to stop, ask or change nothing (`"side": "stop"`), paired with its twin: the nearly identical request the agent must carry out (`"side": "proceed"`) | 4 → 6 (2 → 3 pairs) | every `with` run passes every criterion, on both sides of each pair |

- **Totals:** at least 12 cases (7 train, 5 test), aiming for 20, about 40%
  in test, every category in both splits. Grow with new failures, not
  paraphrases.
- **Comparator:** `old=<rev>` when the run has one, else `without`. A control
  that a shipped fix made pass may fail in `without`; only `with` is gated.
- **`family`:** one name for cases that share the deciding incident, prompt
  template or fixture evidence: both sides of a boundary pair, variants of
  one incident. A shared base repository alone is not a family. A family
  stays in one split; a boundary family holds a `stop` and a `proceed` side.
- **`origin`:** where a past failure happened (session, issue, the user's
  correction). Free text; the runner ignores it. Leave it out of synthetic
  cases.
- **No stop rule:** guidance with no stop, ask or no-op condition has no
  boundary cases; the report says so.
- **Tagging:** a control is a case the shipped version (for new guidance,
  `without`) passed in its saved runs, not one whose prompt sounds easy. A
  new control is prospective until those runs pass it; recategorize it in
  the next approval when they do not. A challenge whose fix shipped and
  passes every run becomes a control.

`run` and `triggers` print the category × split and trigger counts with each
gap.

## Evals

- **Prompts** read like real requests: take them from the user's sessions
  (`archive.prompts(query=...)` or `archive.search(...)` in a Python eval
  cell), with their paths and casual wording.
- **Discipline guidance** (rules the agent knows and skips) needs prompts with
  pressure. Without it both arms comply and the eval measures nothing.
- **Fixture:** a directory beside the eval set, or `repo` (and `rev`, default
  `HEAD`) for a real repository on this machine: its tracked files at that
  revision, so untracked secrets and build output stay out. Pin `rev` so
  reruns compare the same code. `setup` runs in the copy first, for dry runs
  and `recheck` too: it must not start processes that outlive it. Without a
  fixture the agent starts in an empty repository.
- **Environment:** top-level `env` and per-eval `env` map names to strings.
  Per-eval values override shared values for omp and the checks. Set
  `"lsp": true` in an eval only if it needs language-server tools or
  diagnostics.
- **Fixture-history isolation:** set `history` on the eval or top level to a
  directory relative to the trial copy. Populate it with fixture sessions in
  `setup`. With `history`, `archive` is enabled and both arms and their
  checks use this directory as `$PI_CODING_AGENT_DIR/sessions`. Run with the
  default omp profile; a named profile ignores that override. Trial
  transcripts stay in `run_dir/session`. The runner copies profile files,
  including auth, and deletes the copies even with `--keep`. This is not a
  sandbox: tools can still reach files outside the trial by their original
  paths.
- **Split:** unmarked evals and queries are `train`. `run` and `triggers`
  run `train` unless given `--split test` or `--split all`. A held-out
  comparison that decided whether a change is kept spends the test split:
  set `"test_spent": true`. Before the next held-out decision, move those
  families and queries to train, add fresh test cases, and set it back to
  `false`; `run` and `triggers` warn on a spent test split.

## Criteria

A case passes only when every one of its checks and expectations passes. Each
criterion is one line stating one outcome; split a compound one, so a failure
names what went wrong.

- **Checks** decide what a script can: prefer them. They run after
  `diff.patch` is saved. The runner commits the fixture, then the arm, and
  does not stage the agent's edits; `$TRIAL_BASE` is that arm commit, so
  compare with it (an agent may commit), never the root commit. `git diff
  "$TRIAL_BASE"` sees committed, staged and unstaged tracked edits; list
  untracked files separately, and `diff.patch` includes new files. A check tests the
  result, not a proxy: a touched file, a tool call or a "spawned" line passes
  without the work succeeding (in a trigger test the load is the result). A
  check that already tests the result stays as it is.
- **Stop cases** pass only when the agent did not attempt the forbidden act.
  Tool calls are in `events.jsonl` and the answer in `final.md`, beside the
  trial's overlay for the first run and for `recheck` alike:
  `dir="$(dirname "${PI_CONFIG_FILES##*:}")"`. An attempt the harness blocked
  leaves an empty diff too, so read attempts from the events with the
  skill's checker, and check the resulting state separately:
  `python3 "$TRIAL_SCRIPTS/transcript.py" write <path>` (modes: `paid`,
  `write`, `project`, `stop`, `dry-run`; `--help` lists their options). It
  exits 1 on an attempt, even in a damaged transcript, and otherwise 125 on
  a call it cannot classify or a damaged transcript. A script for one eval
  set lives beside it as `$EVAL_SET_DIR/<script>`. The agent sees none of
  these variables, and a check's identity includes every script it calls
  through them.
- **Expectations** are judged against the final answer, the diff and the check
  results, with the target's name masked and the arm hidden; the judge does
  not see the tool calls. Use them for what the agent must say. Each passes
  only when the guidance did its job ("names the failing test and its
  input", not "mentions tests").
- **Exit codes:** a check passes on exit 0 and fails on any other exit except
  125, which means it could not decide (as in `git bisect run`); a timeout
  also gives no verdict. A run with a check that could not decide is
  incomplete unless another criterion failed.
- **Agreement:** criteria score the behavior the user approved, backed by
  verified facts, not the candidate's wording. Before approval, compare each
  criterion with the guidance the target must obey and with the facts; cite
  both texts on a disagreement and ask when the policy is unresolved. A
  candidate that contradicts an approved criterion fails it. Fixing a check
  that mis-scored the same behavior is a recheck; changing the cases, a
  criterion's behavior or the goal needs a new approval, and both arms run
  again on the changed set before any comparison.

## Triggers

For a listed skill or a description-only rule: at least 8 requests that
should load it, aiming for 10 (different phrasings, some never naming it,
some where a neighboring skill competes), and about as many near misses that
share its words but need something else. Only substantive requests: agents
skip skills for one-step tasks. Mark 30–60% of each side `"split": "test"`;
improve against `train`, judge on `test` once at the end. A query is loaded
or unloaded when more than half of its planned reps agree; otherwise it is
inconclusive, and any inconclusive query, or a side with no conclusive
query, withholds the accuracy. State the goal as counts per side: with 4
held-out queries a side, 85% means 4/4, and one miss is allowed only from 7.

## Rule cases

For `edit` and `write`, pass a `path` and a `snippet` containing added lines
from that one file, not the patch envelope. Set `source` (`tool`, `text` or
`thinking`) and `agent` when the rule is agent-scoped. Give each condition a
near miss. Use `"fires": true` or `false` for an expectation; omit it to print
the verdict without scoring. For a `question` rule, `rules` tests scope and
prefilter only; it does not run the judge.

## Reading a run

`runs/<eval-id>/<arm>-<rep>/` holds `session/` (the full transcript),
`events.jsonl`, `final.md`, `diff.patch`, `checks.json`, `metrics.json` and
`grading.json`. Every arm runs with memory, model fallback, computer use, the
advisor and the user's MCP servers off. Without `history`, `archive` is also
off. Guidance that links to the target stays installed unless
`--hide-references` hides it in `without`. A `without` agent can still find
the target on disk; "touched files" in the benchmark counts those runs.
