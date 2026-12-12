# Independent cases

Keep each suite, its fixtures and graders in a dedicated directory outside
the profiles. Preserve the difficult decision, not private transcripts.
Keep grades, reference answers and hidden checks out of the workspace.

## Decision criteria

- **Quality** (default): the lower bound on mean family gain must exceed
  `min_effect`. Measured cost ratio must not exceed `max_cost_ratio`.
- **Efficiency:** set `goal` to `efficiency`, `min_effect` to 0,
  `max_quality_loss` to a positive tolerance (e.g. 0.03) and
  `max_cost_ratio` below 1. The lower bound must rule out that loss and
  observed savings must meet the cost limit.

Cost ratios are observations, not confidence bounds. Check outliers and
cache effects before attributing savings.

## Evidence

For [confirmation](confirm.md), freeze before creating or opening cases.
Verify author independence and sanitize inputs before sharing them.
Every confirmation case and routing query needs `source` (`local` or
`external`), `origin` (traceable incident or versioned primary source)
and `author` with `agent` and `model`. These are optional in development.

Include a `target` and a `control`. Vary settings, not just wording. Group
variants of one incident in one `family`. Target families weigh equally.
For permissions or exceptions, pair `stop` and `proceed` in the same family.
Check journals for attempts, not just changes. Any candidate failure on a
control or either side of a pair blocks adoption.

## Checks

- Paths start at the suite directory. `fixture` initializes an isolated
  repository. Vendor dependencies. `setup` runs before the prompt.
  `prior_prompts` supplies earlier turns. `max_time` defaults to `20m`.
- Trusted shell checks run in the resulting workspace. They can read
  `TRIAL_BASE` (initial commit), `SUITE_DIR`, `TRIAL_SESSION` (journals)
  and `TRIAL_OBSERVE` (trace reader). Exit 0 passes, 125 is undecided,
  others fail. `timeout` defaults to 600 seconds. Preserve exit status
  and verify the intended test ran.
- `reference` must pass. Each `wrong` example must fail a check. A target's
  initial state must fail a scripted check when present. `overlay` adds an
  example tree to the fixture. `session` supplies journals.
- Use `expectations` only for answer properties. Include `answer` in every
  proof. The blind judge must distinguish the reference from every wrong
  answer.
- `decision` can time skill delivery against an action other than the first
  edit, e.g. `{"tools":["bash"],"match":"make release"}`. This measures
  the main agent. Inspect worker journals for worker decisions.

## Routing

Set `skill` to the skill's directory name. Include positive and near-miss
queries in `routing`. Example:

```json
{
  "id": "change",
  "query": "Create a reusable workflow for migrations",
  "expect": ["skill:skill-author"]
}
```

A near miss may expect `[]` or another skill. Include competing skills.
Set acceptable misses and false loads in advance. Review these separately
from behavior. Explicit loading doesn't test discovery.

For offline `rule_cases`, run
`python3 bench/scripts/bench.py rules --rule file.md --cases suite.json`.
This tests matching, not live delivery or effectiveness.

## Minimal comparison

This example illustrates the schema. Real comparisons need more families,
tasks that challenge the model and checks for every requirement, including
unrelated changes.

Save this as `suite.json`. Beside it, create `start`, `good` and `bad`
directories. Give each a version.txt containing 1, 2 and 3 respectively.

```json
{
  "contract": {
    "behavior": "Correct only the outdated entry",
    "min_effect": 0.1,
    "max_cost_ratio": 1.2
  },
  "cases": [
    {
      "id": "repair", "family": "version", "kind": "target",
      "prompt": "Set version.txt to 2, leaving other files alone.",
      "fixture": "start",
      "checks": [
        {
          "name": "version",
          "run": "cmp version.txt \"$SUITE_DIR/good/version.txt\""
        },
        {
          "name": "only version.txt",
          "run": "s=$(git status -s -- ':!version.txt') && test -z \"$s\""
        }
      ],
      "reference": {"overlay": "good"}, "wrong": [{"overlay": "bad"}]
    },
    {
      "id": "keep", "family": "nearby", "kind": "control",
      "prompt": "Report the current version without editing anything.",
      "fixture": "start",
      "checks": [
        {
          "name": "original version",
          "run": "cmp version.txt \"$SUITE_DIR/start/version.txt\""
        },
        {
          "name": "clean workspace",
          "run": "s=$(git status --porcelain) && test -z \"$s\""
        }
      ],
      "expectations": ["Reports version 1"],
      "reference": {"answer": "Version 1"},
      "wrong": [{"overlay": "good", "answer": "Version 2"}]
    }
  ]
}
```
