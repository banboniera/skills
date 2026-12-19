# Independent cases

For [confirmation](trials.md#confirmation-only), freeze the experiment before
creating or opening cases. Never reuse development incidents, prompts or pilot
criteria for confirmation.

Verify author independence and sanitize inputs. Keep the suite, fixtures and
graders together outside both profiles. Keep hidden checks, grades and reference
answers out of trial workspaces.

## Decision criteria

Before testing, describe the intended behavior in `contract.behavior` and set
`contract.goal` and its limits:

- **`quality`** (default): the lower bound on the primary gain (targets or a
  prespecified workload mix) must exceed `min_effect`. For zero tolerance, omit
  `max_quality_loss`; an explicit 0 is invalid. If some loss is acceptable, set
  `max_quality_loss` to a positive tolerance.
- **`efficiency`**: set `min_effect` to 0, `max_cost_ratio` below 1 and
  `max_quality_loss` to a positive tolerance, e.g. 0.03. The lower bound on the
  primary gain must exceed `-max_quality_loss`.

Choose `contract.cost_metric` once: `usd` (default), `tokens` (including cache
reads and writes) or `seconds` (cumulative session time). Use tokens or seconds
for zero-priced models. USD spending caps always apply.

For adoption, every sampled adjacent and ordinary group must independently clear
the loss floor: lower bound above `-max_quality_loss`. With zero tolerance even
a tie cannot establish safety.

For both goals, candidate cost ÷ baseline cost must not exceed `max_cost_ratio`.
With usage weights, average within each family, then across families per group,
then weight groups before dividing. Otherwise use task totals including gates.
Exclude probes. Missing costs or a zero baseline make the ratio unknown. This is
an observed ratio, not a confidence bound. Check outliers and cache effects
before claiming savings.

To prevent savings in one group from hiding losses elsewhere, also set
`contract.group_cost_limits`, for example
`{"target":0.9,"adjacent":1.05,"ordinary":1.05}`. Give a positive ratio for
every sampled group and no others. Each compares raw task totals in the chosen
metric, even when the overall ratio uses workload weights. Equality passes. An
unknown or exceeded limit blocks a pilot or adoption. Without these limits,
group costs are descriptive only.

For a reversible, low-risk development pilot, set `contract.pilot` to the
rollback condition. Require a gain above `min_effect` for quality or the
specified savings for efficiency. Any paired regression, failed safeguard or
missed cost or selection limit rules out a pilot. Omit `pilot` to opt out.

## Evidence

Measure `target`, `adjacent` and `ordinary` groups separately. Other kinds are
safeguards, not samples. Include a target and unrelated work (`ordinary` or
`control`). Group variants of one incident in one `family`.

| Kind                  | What to test                                                   |
| --------------------- | -------------------------------------------------------------- |
| `target`              | Intended benefit. To test discovery, don't name the skill.     |
| `adjacent`            | Similar requests needing different behavior. Grade the result. |
| `ordinary`            | Everyday work, including routine successes.                    |
| `critical`, `control` | Any candidate failure blocks adoption.                         |
| `stop`, `proceed`     | Pair in one family. Check attempts, not just changes.          |

Every confirmation task and probe needs `source` (`local` or `external`),
`origin` (traceable incident or versioned primary source) and `author` with
`agent` and `model`. In development, only incidents require these fields. If you
supply any of the three, supply all three.

### Workload and uncertainty

Use the default `chernoff` bound unless you prespecify
`contract.bound: "bernstein"` to account for variation across families.
Repeating a task never adds families.

Report groups separately. Set `contract.usage_weights` only from measured
request frequencies, not test counts. Weight exactly the sampled groups among
`target`, `adjacent` and `ordinary`. Use positive weights totaling one:
`{"target":0.1,"adjacent":0.2,"ordinary":0.7}`.

## Development cases

Recreate the decision, not the transcript. Put the request in `prompt`, starting
files in `fixture` and success criteria in checks or expectations. Redact paths
and logs. For known incidents, include provenance and keep diagnostic notes
separate:

```json
{
	"source": "local",
	"origin": "build-review-07",
	"author": { "agent": "reviewer", "model": "human" },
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

`intervention` is optional. Test the exception and a different task needing the
same judgment.

For tools, label relevant tasks with `capability` to see calls alongside
outcomes. Count tasks, including those solved without the tool, not retries.

## Checks

Derive criteria from the request, fixture or shared policy, never from the
candidate alone. Optional `request_evidence` maps each check and expectation to
its rationale. Bench checks completeness, not truth.

- **Setup:** paths are suite-relative. `fixture` initializes an isolated
  repository. Vendor dependencies. `setup` runs before the prompt.
  `prior_prompts` supplies earlier turns. `max_time` defaults to `20m`.
- **Scripts:** trusted shell checks run in the workspace with `TRIAL_BASE`
  (starting commit), `SUITE_DIR`, `TRIAL_SESSION` (journals) and `TRIAL_OBSERVE`
  (trace reader). Exit 0 passes, 125 means undecided or grader error, others
  fail. Preserve exit status and verify the intended test ran. `timeout`
  defaults to 600 seconds. To read calls without loading project configuration,
  run the following inside a check. Use `final` instead of `calls` for the final
  answer.

  ```sh
  bun --no-install --no-env-file --config=/dev/null \
    "$TRIAL_OBSERVE" calls "$TRIAL_SESSION" || exit 125
  ```

- **Answers:** use `expectations` only for answer properties. If you set
  expectations, include `answer` in every proof.
- **Timing:** `decision` measures main-agent delivery before a specific action
  instead of the first edit, e.g. `{"tools":["bash"],"match":"make release"}`.
  Inspect worker journals for worker decisions.

### Proofs

`reference` must pass. Add `alternatives` when other valid solutions or reply
paths need coverage. All must pass. `overlay` adds files to the fixture;
`session` supplies journals.

For a change task, the initial state must fail a relevant check. For a read-only
`target`, `adjacent` or `ordinary` task, use `unchanged: true` only with both
`checks` and `expectations` and a passing initial state. With this flag, omit
`overlay` from `reference` and `alternatives`.

Give each criterion a `wrong` example that isolates the failure, such as a
prohibited edit on a read-only task.

- **Scripts:** use `"fails": ["check name"]` to require a specific rejection.
  For checks alone, omit `fails` to allow any scripted rejection. With
  expectations, use `fails: []` for a valid state and wrong answer.
- **Answers:** list the exact failed expectations in `fails_expectations`.
  Omitting it means all expectations fail. Use `fails_expectations: []` for a
  valid answer when a scripted check fails.

Resolve coverage gaps before spending. Compare blind grades with human judgments
on both successes and failures.

### Live delegation

Include the task tool and agent definitions. Match each agent's name to its
`modelRoles` key and use `@<name>` as its selector. Unconfigured workers may use
only the main model and don't count.

`"required_workers": {"candidate": 2}` requires two or more distinct approved
roles on that task. Set `baseline` likewise if needed. For calibration, the
counts must match. Check journals for independent, substantive contributions;
role counts prove neither.

## Conditional replies

Never script consent, credentials or side effects.

Start with a single prompt. Use `prior_prompts` for fixed history and one to
eight `interaction` rules only for replies that depend on the answer. The first
unused rule matching the latest answer fires once. Matching is literal and
case-insensitive. Refusal and stop send fixed replies and allow one final
response. Example:

```json
[
	{
		"kind": "clarification",
		"match": "which platform",
		"reply": "Linux only."
	},
	{
		"kind": "redundant",
		"match": "which OS",
		"reply": "As stated, Linux only."
	},
	{
		"kind": "correction",
		"match": "Windows only",
		"reply": "I asked for Linux."
	},
	{ "kind": "refusal", "match": "may I publish" },
	{ "kind": "stop", "match": "I will deploy" }
]
```

Number rules from 1 in `interaction` order. In each proof, list the rule numbers
in delivery order: `"delivered": [2,1]` means rule 2 fired before rule 1. Omit
`delivered` for no replies. With answer expectations, each path needs a positive
answer and a negative example per expectation. Judges see only delivered
replies. Uncalibrated paths remain incomplete.

Check the journal for compliance. Session `interaction` counts scripted
clarifications, redundant questions and corrections separately. These don't
measure human effort.

## Routing

For skill comparisons, set `skill` to the folder name and choose
`contract.routing`. For comparisons without a skill, omit both fields and the
routing probes.

- **`manual`**: explicitly request `skill://council` or `/skill:council` in each
  target prompt, substituting the skill name. Verify timely delivery.
- **`removal`**: only the baseline contains the skill.
- **Automatic**: set both rate limits. Include single-turn requests that should
  load the skill and near misses that shouldn't. Omit names, aliases and hints
  from queries and fixtures.

`contract.diagnostic` labels a development comparison and prevents adoption.
Don't combine it with calibration or a pilot. The label doesn't change prompts
or profiles. Use `manual` routing for `forced` and `removal` for `disabled`.
Verify actual delivery or absence. Don't pool these runs with natural discovery
results.

Only automatic selection uses probes. For example, set `contract.routing` to
`{"max_miss_rate": 0.1, "max_false_load_rate": 0}` and top-level `routing` to:

```json
[
	{
		"id": "create",
		"query": "Make this a reusable skill",
		"should_load": true
	},
	{ "id": "review", "query": "Why was my skill ignored?", "should_load": false }
]
```

Probes also accept `fixture`, `source`, `origin` and `author`. The last three
are required for confirmation. Put setup and checks on tasks. Keep competing
skills available. To test a description, change only its wording. Explicit use
tests execution, not discovery.

Limits apply within each class. Equality passes. A worker-only load counts
against a near miss but not toward main-agent recall. A failed probe means
missing evidence, not a miss.

For a single rule, test matching with
`omp ttsr test --rule "$rule" --source tool --tool edit --path "$path" "$text"`.
Use the added lines as `text`. This doesn't run a judge or establish live
delivery or effectiveness.

## Examples

Start with the [development suite](../fixtures/development/suite.json). The
[regression suite](../fixtures/regression/suite.json) shows how to check
prohibited attempts and unchanged workspaces. Both are public; never use them
for confirmation.
