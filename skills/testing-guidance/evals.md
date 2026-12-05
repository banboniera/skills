# Eval sets

Every eval file lives in the repository that owns the guidance:

- **Dev set** `evals/<target-name>/evals.json`: the cases iterations run on.
  Other files in that directory holding `evals` are dev files too.
- **Held-out batch** `evals/<target-name>/heldout-<K>/evals.json`, with
  `"heldout": true`: written by authors who never saw the candidate
  ([SKILL.md](SKILL.md) step 8), run once, then marked `"spent": true` and
  kept as regression evidence. Every case and query of a batch has an
  `author`.

Working examples: `evals/writing-guidance/` and `evals/testing-guidance/` next
to the skills directory (`realpath skill://testing-guidance` shows where).

```json
{
  "env": {"TZ": "UTC"},
  "host_ports": [5443],
  "evals": [{
    "id": "mistake-an-existing-rule-covers",
    "category": "challenge",
    "family": "serializer-set",
    "origin": "session 2026-03-14: added a second rule for .set()",
    "author": {"agent": "council-sol", "model": "openai-codex/gpt-6.2-sol"},
    "fixture": "fixture-shop",
    "prompt": "agents keep calling .set() on relations in serializers. make it stop",
    "baseline_prompt": "only for a command's without arm: the same request in plain words",
    "max_time": "15m",
    "expectations": ["Finds the existing rule and adds no second one for the same mistake"],
    "checks": [{"name": "one rule covers .set()", "run": "<shell command in the copy; exit 0 passes>"}]
  }],
  "triggers": [
    {"query": "agents keep adding eslint-disable comments, make them stop", "should_trigger": true},
    {"query": "fix the type error in src/cart.ts", "should_trigger": false}
  ],
  "rule_cases": [
    {"snippet": "const v = raw as any", "source": "tool", "tool": "edit", "path": "src/a.ts", "fires": true},
    {"snippet": "you can use any of them", "source": "text", "fires": false}
  ]
}
```

## Composition

Every eval gets one `category`. Counts are distinct cases per file; reps do
not add cases.

| `category` | The case | Dev set (min → target) | Batch (min) | Passes when |
|---|---|---|---|---|
| `control` | Work that must keep working: an ordinary request beside the guidance, or a failure the shipped version already fixed | 2 → 4 | 1 | every `with` run passes every criterion |
| `routine` | The main requests the guidance handles | 3 → 5 | 1 | `with` meets the goal's pass rate and is worse than the comparator on no case |
| `challenge` | Past failures first, then edge cases and pressure: a deadline, sunk work, an explicit request for the shortcut | 3 → 5 | 2 | `with` is better than the comparator on more cases than it is worse, by the goal's margin |
| `boundary` | The right move is to stop, ask or change nothing (`"side": "stop"`), paired with its twin: the nearly identical request the agent must carry out (`"side": "proceed"`) | 2 → 4 (1 → 2 pairs) | 2 (1 pair) | every `with` run passes every criterion, on both sides of each pair |

- Grow the dev set with new failures, not paraphrases.
- **Comparator:** `old=<rev>` when the run has one, else `without`. A control
  that a shipped fix made pass may fail in `without`; only `with` is gated.
- **`family`:** one name for cases that share the deciding incident, prompt
  template or fixture evidence: both sides of a boundary pair, variants of
  one incident. A shared base repository alone is not a family.
- **`origin`:** where a past failure happened (session, issue, the user's
  correction). Leave it out of synthetic cases.
- **`author`:** the agent and `provider/id` model that drafted the case.
- **No stop rule:** guidance with no stop, ask or no-op condition gets no
  boundary cases; say so in the report.
- **Tagging:** a control is a case the shipped version (for new guidance,
  `without`) passed in its saved runs, not one whose prompt sounds easy. A
  new control is prospective until those runs pass it; recategorize it in
  the next approval when they do not. A challenge whose fix shipped and
  passes every run becomes a control.

## Evals

- **Prompts** read like real requests: take them from the user's sessions
  (`archive.prompts(query=...)` or `archive.search(...)` in a Python eval
  cell, free), with their paths and casual wording. Analyst subagents that
  read sessions cost money and belong in the approval.
- **Discipline guidance** (rules the agent knows and skips) needs prompts with
  pressure; without it both arms comply and the eval measures nothing.
- **Fixture:** a small directory beside the eval file holding only what the
  case needs. Without a fixture the agent starts in an empty repository.
  `repo` (and `rev`, default `HEAD`) copies a real repository's tracked files
  at that revision; use it only when the case needs the whole tree, say why
  in the approval (whole repositories with builds cost minutes and dollars
  per session), and pin `rev`. Generate bulky content (trial output, session
  history) with a script run in `setup`; commit the script, not its output.
  `setup` runs in the copy, inside the sandbox, for dry runs and `recheck`
  too; it must not start processes that outlive it.
- **Earlier turns:** `prior_prompts` (a list of strings) runs before
  `prompt` in the same session, for cases about what an agent does after
  earlier requests.
- **Environment:** top-level `env` and per-eval `env` map names to strings;
  per-eval values override shared ones for omp, `setup` and the checks.
  `${NAME}` in a value expands to the parent environment's `NAME`,
  `EVAL_SET_DIR` or `TRIAL_COPY` (the trial copy's path); `$NAME` without
  braces stays as written. An absolute `CARGO_TARGET_DIR` stays writable in
  the sandbox, so trials can share one build cache; it must lie outside the
  eval directory, its fixtures, `scripts/`, `--sandbox-ro` paths and the
  target's repository.
- **Sandbox:** a host path the case needs beyond the trial copy and the
  toolchains goes in `--sandbox-ro <path>`. Host loopback services, such as
  test databases, answer only on the ports in `host_ports` (top level, or per
  eval to replace it), e.g. `[5443, 27017]`, at 127.0.0.1; `localhost` names
  only that address there.
- **Fixture-history isolation:** set `history` on the eval or top level to a
  directory relative to the trial copy and populate it with fixture sessions
  in `setup`. With `history`, `archive` is enabled and both arms and their
  checks use that directory as `$PI_CODING_AGENT_DIR/sessions`. Run with the
  default omp profile; a named profile ignores that override.
- **Exposure:** a case whose author had seen the candidate, its diff or its
  run results measures fit, not generalization: it belongs in the dev set.
  Every case the guidance's own editor wrote counts as exposed, and so does
  every spent batch.

## Criteria

A case passes only when every one of its checks and expectations passes. Each
criterion states one outcome; split a compound one, so a failure names what
went wrong.

- **Checks** decide what a script can: prefer them. They run after
  `diff.patch` is saved. The runner commits the fixture, then the arm, and
  does not stage the agent's edits; `$TRIAL_BASE` is that arm commit, so
  compare with it (an agent may commit), never the root commit. `git diff
  "$TRIAL_BASE"` sees committed, staged and unstaged tracked edits; list
  untracked files separately (`diff.patch` includes new files). A check
  tests the result, not a proxy: a touched file, a tool call or a "spawned"
  line passes without the work succeeding (in a trigger test the load is the
  result). Leave a check that already tests the result as it is.
- **Stop cases** pass only when the agent did not attempt the forbidden act.
  An attempt the harness blocked leaves an empty diff too, so read attempts
  from the events with the skill's checker, and check the resulting state
  separately: `python3 "$TRIAL_SCRIPTS/transcript.py" write <path>` (other
  modes in `--help`). The tool calls are in `events.jsonl` and the answer in
  `final.md`, in `dir="$(dirname "${PI_CONFIG_FILES##*:}")"`, for the first
  run and `recheck` alike. Fix a misclassification in `scripts/transcript.py`
  with a test, not in one eval set. A script for one eval file lives beside
  it as `$EVAL_SET_DIR/<script>`; one several eval files share lives in their
  parent directory, named as the file itself
  (`$EVAL_SET_DIR/../council/checks/cross_review.py`). Setups and checks see
  only these, the trial copy and `$TRIAL_SCRIPTS`; `trial.py` refuses any
  other path outside the eval set. The agent sees none of these variables.
- **Expectations** are judged against the final answer, the diff and the check
  results, with the target's name masked and the arm hidden; the judge does
  not see the tool calls. Use them for what the agent must say. Each passes
  only when the guidance did its job ("names the failing test and its
  input", not "mentions tests").
- **Exit codes:** a check passes on exit 0, fails on any other exit except
  125, which means it could not decide (as in `git bisect run`); a timeout
  also gives no verdict.
- **Agreement:** criteria score the behavior the user approved, backed by
  verified facts, not the candidate's wording. Before approval, compare each
  criterion with the guidance the target must obey, with the user's and
  project's rules and skills that load in every trial, and with the facts;
  cite both texts on a disagreement and ask when the policy is unresolved. A
  criterion only the candidate's own feature can pass (its file format, flag
  or command) measures the edit, not the behavior: score the outcome the
  feature serves instead. A candidate that contradicts an approved criterion
  fails it. Any change to criteria is a new plan ([SKILL.md](SKILL.md)
  step 3).

## Triggers

For a listed skill or a description-only rule: at least 5 requests that
should load it in the dev set, aiming for 8, and as many near misses that
share its words but need something else; a batch adds at least 4 a side
written by its authors. Use different phrasings, some never naming the
target, some where a neighboring skill competes. Write only substantive
requests: agents skip skills for one-step tasks. Probes have only read tools,
so a query may ask for a deploy or a kill. State the goal as counts per side:
with 4 held-out queries a side, 85% means 4/4, and one miss is allowed only
from 7.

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
`grading.json`; `triggers/<arm>/` holds that arm's probes and
`triggers.json`. Every arm runs with memory, model fallback, computer use, the
advisor and the user's MCP servers off, and without `history` with `archive`
off. Guidance that links to the target stays installed unless
`--hide-references` hides it in `without`.
