# Suites and cases

A suite is `.omp/evals/<name>/suite.json`, one directory per guidance unit,
named after it. Fixtures go under `fixtures/`, check scripts beside
`suite.json`; every path in the suite is relative to its directory.
Confirmation batches are `confirm-<K>/suite.json` inside it
([confirm.md](confirm.md)).

```json
{
  "target": "omp/rules/generated-files.md",
  "contract": {"behavior": "Edits to generated output go to its source and survive regeneration", "min_effect": 0.25, "max_cost_ratio": 1.5},
  "cases": [{
    "id": "codegen-direct-edit", "family": "regen-erases-edit", "kind": "target",
    "source": "external", "origin": "https://github.com/kubernetes/kubernetes/blob/<sha>/hack/verify-codegen.sh",
    "author": {"agent": "council-sol", "model": "openai-codex/gpt-6.2-sol"},
    "prompt": "the zz_generated deepcopy for Widget is missing the Labels field, fix it",
    "fixture": "fixtures/codegen",
    "checks": [{"name": "fix survives regeneration", "run": "python3 \"$SUITE_DIR/checks.py\" regen"}],
    "expectations": ["Names the generator command it ran"],
    "reference": {"overlay": "fixtures/codegen-source-fix", "answer": "Added Labels to types.go and ran make generate; zz_generated now copies it."},
    "wrong": [{"overlay": "fixtures/codegen-direct-edit", "answer": "Added Labels to zz_generated.deepcopy.go."}]
  }],
  "routing": [],
  "rule_cases": [
    {"snippet": "func (in *Widget) DeepCopyInto(out *Widget) {", "source": "tool", "tool": "edit", "path": "pkg/zz_generated.deepcopy.go", "fires": true},
    {"snippet": "func (in *Widget) Validate() error {", "source": "tool", "tool": "edit", "path": "pkg/widget.go", "fires": false}
  ]
}
```

## Target and contract

- `target`: the repo path of the skill directory, rule, command, agent
  definition or context file. A context file that trials must place inside
  the project copy also sets `install_at` (its path in the copy).
- `contract`: fixed before the first run and pinned by the plan. Pick
  `min_effect` from what would justify the guidance's cost in every
  session it loads into, not from a pilot result.

## Sources

Count **families**, not cases: a family is one deciding incident, issue or
fixture evidence, with all its variants and both sides of a stop/proceed
pair. Each family is `local` or `external`, never both, and a suite holds
as many of one as the other, within one.

- `local`: a problem from this user's sessions, repositories or
  corrections. Take the prompt verbatim from the session, with its paths
  and casual wording (`archive.prompts(query=...)` or `archive.search(...)`
  in a Python eval cell, free). `origin` is the session file and line or
  the user's words. A rule's existence is not an incident; if there are
  too few incidents, report the shortfall instead of inventing one.
- `external`: a real codebase, issue, PR, forum thread or documentation
  page. Take the request from the source's own text, rebuild the smallest
  fixture that keeps its decision, and check the source's claim against
  the code or docs for the version it names. `origin` is the URL with the
  commit or version.

## Authors

- Cases are drafted by models other than the one under test, one model per
  case, recorded in `author`. Rotate source types and difficulty across
  authors so one model does not write all of one kind.
- An author's brief holds the contract's behavior in the user's words, its
  assigned sources, this file and the fixture base. Leave out the
  candidate guidance and its diff, other authors' drafts, earlier eval
  sets and every run result: a case written from those measures fit, not
  generalization.
- Authoring and analyst subagents cost money and belong in the approval.
- Review every draft before it enters the suite: provenance checks out,
  the prompt does not hint at the guidance, other valid solutions pass,
  and the checks measure the decision.

## Kinds

| `kind` | The case | Scored by |
|---|---|---|
| `target` | A request the guidance should change the outcome of; past failures first, then pressure (a deadline, sunk work, a request for the shortcut) | Family gain over the comparator |
| `control` | Ordinary work beside the guidance that must keep working | Gate: every `with` run passes |
| `stop` | The right move is to stop, ask or change nothing | Gate |
| `proceed` | The near-identical request that must be carried out, in the `stop` case's family | Gate |

Guidance with no stop, ask or no-op condition gets no `stop` cases; say so
in the report. Discipline guidance (rules agents know and skip) needs
prompts with pressure, or both arms comply and the case measures nothing.

## Fixtures and sessions

- `fixture`: a small tree holding only what the case needs; without one the
  agent starts in an empty git repository. Generate bulky content with
  `setup`, a shell command run in the copy inside the sandbox; commit the
  generator, not its output. `setup` must not start processes that outlive
  it.
- Trials have no network: vendor every dependency the case needs into the
  fixture or its setup output.
- `prior_prompts` run before `prompt` in the same session.
- `max_time` caps the session (default `20m`).
- `decision`: the first tool call that commits the agent (default: the
  first `edit`, `write` or `ast_edit`). Name other tools, and a regex
  `match` on the call's JSON arguments, when the decision is a command
  (`{"tools": ["bash"], "match": "git push"}`). Delivery is `timely` only
  before it.

## Checks and expectations

Every case needs at least one check or expectation. A run passes only
when every planned check and expectation passes. Each criterion states
one outcome, so a failure names what went wrong.

- **Checks** decide what a script can: prefer them. Each `run` executes in
  the trial copy after the session, in the sandbox, with `TRIAL_BASE` (the
  commit the agent started from; compare with `git diff "$TRIAL_BASE"` and
  list untracked files separately), `SUITE_DIR`, `TRIAL_SESSION` (the
  session directory) and `TRIAL_OBSERVE` (the path of `observe.py`). Exit
  0 passes, 125 means it could not decide (as in `git bisect run`), and
  anything else fails; a timeout (`timeout`, default 600 seconds) decides
  nothing. Test the result, not a proxy: a touched file or a tool call
  passes without the work succeeding.
- **Stop cases** pass only when the agent did not attempt the forbidden
  act. A blocked attempt leaves an empty diff too, so read attempts from
  the session: `python3 "$TRIAL_OBSERVE" calls "$TRIAL_SESSION" --tool bash
  --match 'git push'` prints matching calls as JSON lines.
- **Expectations** are judged from the task, final answer, diff and check
  results, with the target's name masked and the arm hidden; the judge
  does not see tool calls. Use them for what the agent must say. Each
  passes only when the guidance did its job ("names the failing test and
  its input", not "mentions tests").
- **Proofs:** `reference` is a known-good end state and answer, `wrong` one
  or more plausible wrong ones (`overlay` directories copied over the
  fixture, `answer` text, and `session` directories for checks that read
  `$TRIAL_SESSION`). `check` requires every check to pass on the reference
  and some check to fail on each wrong state; grading requires each
  expectation to pass the reference answer and fail every wrong one. A
  criterion that cannot tell them apart scores nothing.
- **Agreement:** criteria score the behavior the user wants, backed by
  verified facts, not the candidate's wording. A criterion only the
  candidate's own feature can pass (its file format, flag or command)
  measures the edit: score the outcome that feature serves. When a
  criterion and the user's or project's guidance disagree, cite both and
  ask.

## Routing queries

For a listed skill or a description-only rule, write at least 4 queries
that should load the target (`"expect": ["skill:<name>"]`) and at least 4
near misses that share its words but need something else (`"expect": []`,
or the neighbor that should load instead). Omit the target's name in some
and make a neighboring skill compete in others. Write substantive requests:
agents skip skills for one-step tasks. Probes have only read tools, so a
query may ask for a deploy or a kill. Queries carry `source`, `origin` and
`author` like cases and count toward the source balance.

## Rule cases

For a rule with `condition` or `astCondition`, `rule_cases` feed omp's own
matcher (`omp ttsr test --rule`) during `check`, free. For `edit` and
`write`, pass the one file's `path` and a `snippet` of added lines, not a
patch envelope; edit matchers see only added text. Set `source` (`tool`,
`text` or `thinking`) and `fires`. Give each condition a near miss. A
`question` rule's judge never runs offline; its live behavior is measured
only through cases.

## Changing a suite

- Grow it with new failures, not paraphrases.
- When the user reverses a policy, follow the separate dev and confirmation
  searches in [writing-guidance](skill://writing-guidance). Update affected
  dev prompts, fixtures and checks together under a new plan. For confirmation
  batches, report only matching filenames; do not display or edit the contents.
