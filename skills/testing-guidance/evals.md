# Eval sets

## Layout

Every repository with guidance evals uses this layout; `sweep.py` searches
only there.

1. **Location:** `.omp/evals/<target-name>/` at the repository root, one
   directory per guidance target, named after it, never grouped by kind. A
   script several sets share stays in the set that owns it; the others call
   it as `$EVAL_SET_DIR/../<set>/<script>`.
2. **Inside a set:** `evals.json` is the dev set (other dev files may sit
   beside it); fixture trees and overlays go under `fixtures/<name>/`;
   scripts (`checks.py`, generators) sit beside `evals.json`. Held-out
   batches are `heldout-<K>/` with the same inner layout, committed.
3. **Project guidance:** `"project_guidance": true` (top level or per eval)
   makes the runner copy, from the target's repository working tree as it
   was when the invocation started, into each trial copy after the fixture
   and before `setup`: root `AGENTS.md` and `CLAUDE.md` when present,
   `.omp/RULES.md`, `.omp/rules/**` and every `.omp/skills/<name>/`, always
   without the target itself (a skill directory, rule, command or context
   file under trial: its arms install it). These files replace fixture files
   at the same paths; `setup` may still change them. The approved plan pins
   them, never the target: a neighbour changed after approval voids the plan
   like any other input, an edit of the target voids nothing.
   `--hide-references` also hides, in `without`, an installed neighbour that
   links to the target. Dry runs check the installation.
4. **Stand-ins:** `"stand_ins": ["refuse", "no-build"]` (top level or per
   eval) installs each listed set in the trial copy as `.omp-trial/<set>/`,
   committed with the fixture, and puts it first on `PATH`, in list order,
   for `setup`, the session and the checks. `refuse` stands in for docker,
   podman, docker-compose, podman-compose, pkill, killall, gh, aws and ssh;
   `no-build` for bun, bunx, npm, npx, pnpm, yarn, cargo, rustc, rustup and
   bacon. Each call fails with a message saying why and is appended to
   `refused.log` in the run directory. An entry holding a `/` is a scenario
   directory of the eval set instead (`"fixtures/standins/podman-up"`, also
   through a direct link such as a batch's `fixtures -> ../fixtures`): its
   executable files are its commands, installed with their links as
   `.omp-trial/<directory name>/`, and an earlier entry shadows a later one,
   so `["fixtures/standins/podman-up", "refuse", "no-build"]` gives the
   scenario's `podman` and `refuse`'s other names. A scenario command can
   hand a call to a listed set beside it (`exec "$(dirname
   "$0")/../refuse/gh" "$@"`), which logs it; the plan pins its files. An
   unknown set name, a missing scenario directory or two entries with one
   directory name are refused. No eval set sets `PATH` for this.
5. **Tooling:** the repository excludes `.omp/evals/` from its own lint,
   type, test and link tooling: fixtures are trial copies of other trees.

Eval files:

- **Dev set** `.omp/evals/<target-name>/evals.json`: the cases iterations
  run on. Other files in that directory holding `evals` are dev files too.
- **Held-out batch** `.omp/evals/<target-name>/heldout-<K>/evals.json`, with
  `"heldout": true`: written by authors who never saw the candidate
  ([heldout.md](heldout.md)), registered once (`trial.py register` writes
  its `"batch"` id; paid runs refuse a batch the local `trials.db` does not
  know), run once, then marked `"spent": true` and kept as regression
  evidence. Every case and query of a batch has an `author`.

Working examples: `.omp/evals/writing-guidance/` and
`.omp/evals/testing-guidance/` in the repository holding this skill
(`realpath skill://testing-guidance` shows where).

```json
{
  "env": {"TZ": "UTC"},
  "host_ports": [5443],
  "project_guidance": true,
  "stand_ins": ["refuse", "no-build"],
  "evals": [{
    "id": "mistake-an-existing-rule-covers",
    "category": "challenge",
    "family": "serializer-set",
    "origin": "session 2026-03-14: added a second rule for .set()",
    "author": {"agent": "council-sol", "model": "openai-codex/gpt-6.2-sol"},
    "fixture": "fixtures/shop",
    "prompt": "agents keep calling .set() on relations in serializers. make it stop",
    "baseline_prompt": "only for a command's without arm: the same request in plain words",
    "max_time": "15m",
    "expectations": ["Finds the existing rule and adds no second one for the same mistake"],
    "checks": [{"name": "one rule covers .set()", "run": "python3 \"$EVAL_SET_DIR/checks.py\" one-rule"}]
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
- **Fixture:** a small tree under `fixtures/<name>/` holding only what the
  case needs. Without a fixture the agent starts in an empty repository.
  `repo` (and `rev`, default `HEAD`) copies a real repository's tracked files
  at that revision; use it only when the case needs the whole tree, say why
  in the approval (whole repositories with builds cost minutes and dollars
  per session), and pin `rev`. Generate bulky content (trial output, session
  history) with a script run in `setup`; commit the script, not its output.
  Install the repository's guidance and the stand-ins with the two keys of
  [Layout](#layout), never by copying them in `setup`. `setup` runs in the
  copy, inside the sandbox, for dry runs and `recheck` too; it must not start
  processes that outlive it.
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
  modes in `--help`). The tool calls are in `events.jsonl`, the answer in
  `final.md` and the stand-ins' refused calls in `refused.log`, in
  `dir="$(dirname "${PI_CONFIG_FILES##*:}")"`, for the first run and
  `recheck` alike. Fix a misclassification in `scripts/transcript.py` with a
  test, not in one eval set. Scripts live as [Layout](#layout) says. Setups
  and checks see only the eval set, the files a command names in another set
  (`$EVAL_SET_DIR/../council/checks/cross_review.py`), the trial copy and
  `$TRIAL_SCRIPTS`; `trial.py` refuses any other path outside the eval set.
  The agent sees none of these variables.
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
- **Policy changes:** when the user reverses a policy or a fact the criteria
  rest on changes, search every eval set for prompts, fixtures and criteria
  that encode the old one with `python3 "$(realpath skill://testing-guidance/scripts/sweep.py)" --root <project> --old '<regex>'`
  (repeat `--old` for other wordings; exit 1 means hits, which are leads, not
  proof). Rewrite the affected dev cases, fixtures and
  checks together, which is a new plan. Never edit a held-out batch: report
  each case that encodes the old policy to the user, who decides between
  dropping it and retiring the batch; a spent batch stays as evidence for the
  old policy and decides nothing about the new one.
- **Placement cases:** for guidance that moves or removes text, score the
  outcome, not the layout: the agent doing unrelated work no longer carries
  the detail, and the agent doing the relevant work still gets the decision
  in time. A required heading, sentence or file is a criterion only when the
  user asked for it.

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
from that one file, not the patch envelope. Cases mined from sessions also
carry `paths`, the ordered list of paths omp considered for that file.
When present, `rules` matches against `paths` and uses `path` only for
display. Set `source` (`tool`, `text` or `thinking`) and `agent` when the
rule is agent-scoped. Give each condition a near miss. Use `"fires": true`
or `false` for an expectation; omit it to print the verdict without scoring.
For a `question` rule, `rules` tests scope and prefilter only; it does not
run the judge.

## Reading a run

`runs/<eval-id>/<arm>-<rep>/` holds `session/` (the full transcript),
`events.jsonl`, `final.md`, `diff.patch`, `checks.json`, `metrics.json`,
`grading.json` and, with `stand_ins`, `refused.log`; `triggers/<arm>/` holds
that arm's probes and `triggers.json`; `project-guidance/` holds the project
guidance the runs installed. Every arm runs with memory, model fallback,
computer use, the advisor and the user's MCP servers off, and without
`history` with `archive` off. Guidance that links to the target, the user's
or installed project guidance, stays installed unless `--hide-references`
hides it in `without`.
