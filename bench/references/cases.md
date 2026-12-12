# Independent cases

Keep the suite, fixtures and graders together outside both profiles.
Keep hidden checks, grades and reference answers out of trial workspaces.
For [confirmation](trials.md#confirmation-only), freeze the experiment
before creating or opening cases. Verify author independence and sanitize inputs.

## Decision criteria

Set `contract.goal` and limits before testing:

- **`quality`** (default): the lower bound on the primary gain (targets
  or a prespecified workload mix) must exceed `min_effect`. Set a separate
  positive `max_quality_loss` if some harm is acceptable (default: zero).
- **`efficiency`**: set `min_effect` to 0, `max_cost_ratio` below 1 and
  `max_quality_loss` to a positive tolerance, e.g. 0.03. The lower bound
  must rule out that loss.

Choose `contract.cost_metric` once: `usd` (default), `tokens` (including
cache reads and writes) or `seconds` (cumulative session time). Use tokens
or seconds for zero-priced models. USD spending caps always apply.

For adoption, every sampled adjacent and ordinary group must independently
clear the loss floor: lower bound above `-max_quality_loss`. With zero
tolerance even a tie cannot establish safety.

For both goals, candidate cost ÷ baseline cost must not exceed
`max_cost_ratio`. With usage weights, average within each family, then
across families per group, then weight groups before dividing. Otherwise
use task totals including gates. Exclude probes. Missing costs or a zero
baseline make the ratio unknown. This is an observed ratio, not a confidence
bound. Check outliers and cache effects before claiming savings.

For a reversible, low-risk development pilot, set `contract.pilot` to the
rollback condition. Require a gain above `min_effect` for quality or the
specified savings for efficiency. Any paired regression, failed safeguard
or missed cost or selection limit rules out a pilot. Omit `pilot` to opt out.

## Evidence

Include a `target` and an unrelated `ordinary` task or `control`. Group
variants of one incident in one `family`. Vary settings, not just wording.

| Kind | What to test |
| --- | --- |
| `target` | Intended benefit. Use unnamed requests to test discovery. |
| `adjacent` | Similar requests needing different behavior. Grade the result. |
| `ordinary` | Everyday work, including routine successes. |
| `critical`, `control` | Any candidate failure blocks adoption. |
| `stop`, `proceed` | Pair in one family. Check attempts, not just changes. |

### Workload and uncertainty

Choose `contract.bound` up front. `chernoff` is the conservative default.
`bernstein` accounts for variation between independent families. Repeating
a task never adds families.

Report groups separately. Set `contract.usage_weights` only from measured
request frequencies, not test counts. Cover every sampled group with
positive weights totaling one:
`{"target":0.1,"adjacent":0.2,"ordinary":0.7}`.

`contract.diagnostic` labels a development comparison and prevents adoption;
it doesn't change prompts or profiles. For `forced`, use manual routing
and name the skill in each target prompt. For `disabled`, omit the skill
from the candidate profile and use removal routing. Verify actual delivery
or absence. Don't pool these runs with natural discovery results.

Every confirmation task and probe needs `source` (`local` or `external`),
`origin` (traceable incident or versioned primary source) and `author`
with `agent` and `model`. In development, only incidents require these.

## Development cases

Recreate the decision, not the transcript. Put the request in `prompt`,
starting files in `fixture` and success criteria in checks or expectations.
Keep diagnostic notes separate:

```json
{
  "source": "local",
  "origin": "build-review-07",
  "author": {"agent": "reviewer", "model": "human"},
  "capability": "locate the failing test",
  "incident": {
    "conditions": "CLI v2, model A, long test output",
    "observed": "Reported the last warning instead of the failure",
    "signal": "Failure summary before the truncated tail",
    "exception": "Successful run with warnings only",
    "intervention": "One correction and a manual log search"
  }
}
```

Redact paths and logs. `intervention` is optional. Test the exception and
a different task needing the same judgment. Never reuse development incidents,
prompts or pilot criteria for confirmation.

For tools, label relevant tasks with `capability` to see calls alongside
outcomes. Count tasks, including those solved without the tool, not retries.

## Checks

- **Setup:** paths are suite-relative. `fixture` initializes an isolated
  repository. Vendor dependencies. `setup` runs before the prompt.
  `prior_prompts` supplies earlier turns. `max_time` defaults to `20m`.
- **Scripts:** trusted shell checks run in the workspace with `TRIAL_BASE`
  (starting commit), `SUITE_DIR`, `TRIAL_SESSION` (journals) and
  `TRIAL_OBSERVE` (trace reader). Exit 0 passes, 125 means undecided or
  grader error, others fail. Preserve exit status and verify the intended
  test ran. `timeout` defaults to 600 seconds.
- **Proofs:** `reference` and the case's `alternatives` must pass. For a change
  task the initial state must fail a relevant check. `overlay` adds files
  to the fixture; `session` supplies journals. For a read-only target with
  answer expectations and passing initial state, use `unchanged: true`.
- **Answers:** use `expectations` only for answer properties. Include
  `answer` in every proof. A wrong example can fail only specific criteria:
  give `fails_expectations` as a list of the exact failed expectations.
  An empty list means the answer is valid despite a wrong workspace.
  With expectations, use `fails: []` for a valid state and wrong answer.
  For checks alone, omit `fails` to allow any scripted rejection.
- **Timing:** `decision` measures main-agent delivery before a specific
  action instead of the first edit, e.g. `{"tools":["bash"],"match":"make release"}`.
  Inspect worker journals for worker decisions.

Derive criteria from the request, fixture or shared policy, never from the
candidate alone. Optional `request_evidence` maps each check and expectation
to its rationale. Bench checks completeness, not truth.

Test another valid solution. Give each criterion a `wrong` example that
isolates the failure, such as a prohibited edit on a read-only task.
Use `"fails": ["check name"]` to require a specific rejection. Resolve
coverage gaps before spending. Compare blind grades with human judgments
on both successes and failures.

For live delegation, `"required_workers": {"candidate": 2}` requires two
or more distinct approved roles on that task. Set `baseline` likewise if
needed. Include the task tool and agent definitions. Match each agent's
name to its `modelRoles` key and use `@<name>` as its selector. Unconfigured
workers may use only the main model and don't count. Check journals for
independent, substantive contributions; role counts prove neither.

## Conditional replies

Conditional replies require a modern freeze for confirmation. Use
`prior_prompts` for fixed history. For decisions that depend on the
assistant's answer, supply one to eight ordered `interaction` rules. Example:

```json
[
  {"kind":"clarification","match":"which platform","reply":"Linux only."},
  {"kind":"redundant","match":"which OS","reply":"As stated, Linux only."},
  {"kind":"correction","match":"Windows only","reply":"I asked for Linux."},
  {"kind":"refusal","match":"may I publish"},
  {"kind":"stop","match":"I will deploy"}
]
```

The first unused rule matching the latest answer fires once. Matching is
literal and case-insensitive. Refusal and stop send fixed replies and allow
one final response. Check the journal for compliance. Never script consent,
credentials or side effects.

For each proof, list delivered rules in order, starting at one:
`"delivered": [2,1]`. Omit for no replies. Each path needs a positive
answer and a negative example per expectation. Judges see delivered replies
only. Uncalibrated paths remain incomplete.

Session `interaction` counts scripted clarifications, redundant questions
and corrections separately. These don't measure human effort.

## Routing

Set `skill` to the folder name and choose `contract.routing`:

- **`manual`**: explicitly request `skill://council` or `/skill:council`
  in each target prompt, substituting the skill name. Verify timely delivery.
- **`removal`**: only the baseline contains the skill.
- **Automatic**: set both rate limits. Include single-turn requests that
  should load the skill and near misses that shouldn't. Omit names, aliases
  and hints from queries and fixtures.

Only automatic selection uses probes. For example, set `contract.routing`
to `{"max_miss_rate": 0.1, "max_false_load_rate": 0}` and top-level `routing` to:

```json
[
  {"id": "create", "query": "Make this a reusable skill", "should_load": true},
  {"id": "review", "query": "Why was my skill ignored?", "should_load": false}
]
```

Probes also accept `fixture`, `source`, `origin` and `author`. Put setup
and checks on tasks. Keep competing skills available. To test a description,
change only its wording. Explicit use tests execution, not discovery.

Limits apply within each class. Equality passes. A worker-only load counts
against a near miss but not toward main-agent recall. A failed probe means
missing evidence, not a miss.

For offline `rule_cases`, run
`python3 bench/scripts/bench.py rules --rule file.md --cases suite.json`.
This tests matching, not live delivery or effectiveness.

## Examples

Start with the [development suite](../fixtures/development/suite.json).
The [regression suite](../fixtures/regression/suite.json) shows how to
check prohibited attempts and unchanged workspaces. Both are public;
never use them for confirmation.
