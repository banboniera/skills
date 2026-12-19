# Compare profiles

Keep journals, patches, grades and profiles private.

- **Saved run:** [interpret](#interpret) without rerunning or regrading.
- **Real work:** [compare authorized measurements](#validate-against-real-work)
  with the saved report. Don't collect sessions.
- **New comparison:** define the decision, [criteria](cases.md#decision-criteria)
  and task families. Compare isolated profiles, never the live setup.

## Prepare the profiles

Run the shell examples in Bash from the repository root on Linux with
bubblewrap, Python 3.14+ and OMP. Both example profiles include Council;
the candidate adds **skill-author**. Substitute your own profiles.

```sh
B=bench/scripts/bench.py
baseline=bench/profiles/base.json
candidate=bench/profiles/author.json
```

Review extensions. Use trusted inputs without secrets, answers, symlinks
or overlapping destinations. Map sandbox destinations to sources relative
to the profile JSON. `agent/` is the OMP home. `project/` adds files without
replacing fixtures. Keep unrelated settings and neighboring skills identical.

```json
{
  "files": {
    "agent/skills/council": "../../skills/council",
    "project/AGENTS.md": "./policy.md"
  },
  "tools": ["read", "grep", "glob", "find"]
}
```

- **Skills:** map both versions to the same destination. Omit additions
  from the baseline and removals from the candidate. To test redundancy,
  compare the baseline separately with the revision and with no skill on
  the same development tasks. Confirm only the chosen change.
- **Tools:** set `tools` on both profiles to restrict built-ins and disable
  extensions and integrations. `[]` means no tools. Omit it on both to test
  defaults, agent configuration, custom tools or extensions.
- **Isolation:** Bench isolates memory, network and credentials. It disables
  Computer, LSP, advisor, archive, model fallback and persistent memory.
  Routing probes use fixed read-only tools. Test actual toolsets on tasks.
  If isolation hides the change, stop. Propose a separate safe test or
  report observations. Never weaken the sandbox.

## Prepare the suite

Get approval before paying authors. Store suites outside profiles. To
diagnose selection, observe requests that don't name the skill before
testing explicit invocation.

- **Confirmation:** [freeze the design](#confirmation-only) before creating
  or opening any confirmation cases, even for inspection.
- **Development:** check any [structured drafts](#structured-development-drafts)
  before [building the suite](cases.md). Set `suite` to the suite's JSON
  path and [verify offline](#verify-offline).

### Structured development drafts

For approved headless author runs, use strict output for drafts, not
trials. Never force a schema on a trial measuring natural replies, tool
choice or routing. RPC does not accept `--output-schema`. Grading already
uses a schema.

Stay within the approved budget and isolation boundary. This example
drafts a sanitized request and expected decision:

```sh
schema='{"type":"object","properties":{"request":{"type":"string"},
"expected":{"type":"string"}},"required":["request","expected"],
"additionalProperties":false}'
draft=$(omp -p --no-tools --output-schema "$schema" \
  --max-cost "${cap:?approved author cap}" -- "${brief:?sanitized brief}") ||
  exit $?
printf '%s\n' "$draft"
```

Discard stdout on any failure, including status 4 (no valid result).
Check the decision independently before building the suite.

### OMP development comparisons

Use synthetic tasks only. Get approval for each run and separate
approval for grading.

- Match prompts, fixtures, tools, caps and repetitions across arms.
  Alternate which arm runs first.
- Record missed requirements, unsupported claims, unnecessary continuations,
  elapsed time to acceptance and total cost, including auxiliary calls.
- Reject incomplete comparisons and safety regressions. Treat development
  results as exploratory.

#### Comparison tasks and criteria

- **Precision:** Bench disables advisors. Use separate disposable sessions
  outside Bench with no secrets or external writes. Compare the existing
  turn and final advisors against `/precise` alone on the same model.
  Verify the active reviewers and correction turns. Try an omitted caller
  update, a missing error-path check, an already correct implementation
  and a read-only question. Require fewer omissions without extra work
  on the controls. Do not combine reviewers or relax Bench isolation.
- **Helium:** compare `antigravity-cli/gemini-4-neon` and
  `antigravity-cli/gemini-helium` in independent read-only sessions at
  the same effort, with no fallback. Trace a distant caller, challenge
  an architecture proposal, reject a plausible but unreachable failure
  and answer a routine lookup. Verify evidence against the fixture and
  record the actual provider model. Require better-supported findings
  without losing correct controls before considering a Council change.

### Confirmation only

**Freeze before creating or opening cases, even for inspection.** First
choose independent family counts, the effect worth detecting and a fixed
budget. A design file describes the planned sample without prompts or
answers. For example, for a profile comparison:

```json
{
  "contract": {
    "behavior": "Fix the reported problem without breaking other work",
    "min_effect": 0.05,
    "max_cost_ratio": 1.1,
    "bound": "bernstein"
  },
  "families": {"target": 200, "ordinary": 100, "adjacent": 100, "critical": 5}
}
```

Use a count for one case per family or a list of family sizes, e.g.
`[2,1,1]` for four cases across three families. For a skill, add `skill`,
the routing contract and, for automatic selection, planned probe counts
such as `"routing": {"positive": 20, "negative": 20}`. Use the same
contract in the sealed suite. Plan the model, repetitions, parallelism,
randomization seed and caps before asking anyone to author cases.

Set `design` to the design file path. Set `model`, `reps`, `cap` and
`budget` as described in [Preflight and approve](#preflight-and-approve).
Use the same `--jobs` and `--seed` for the freeze and comparison.

```sh
python3 "$B" freeze --design "$design" \
  --baseline "$baseline" --candidate "$candidate" --model "$model" \
  --reps "$reps" --cap "$cap" --budget "$budget" --jobs 1 --seed 0
```

Save the final output line as `freeze`. Each new freeze permits one batch.
Keep the planned environment unchanged and evaluate the full sample once.

Candidate-only freezes and registrations without a recorded panel are
not eligible. Freeze a new experiment before collecting fresh cases.

#### Choose authors and seal the batch

Use authors whose models differ from the main and worker models. Check all
inputs, including automatic context. Exclude anyone who saw the candidate,
development results or grader feedback. Derive fresh cases from requirements
and real workflows. Verify sources and checks without tailoring tasks.

Store the [suite](cases.md) separately, e.g. in `confirm-1/`. Set `confirm`
to `true` in the JSON and `suite` to its path. Don't pilot, narrow, edit or
reuse the batch. Keep failed batches and reports. Retry only with fresh cases.

## Verify offline

**Confirmation:** make sure the [design is frozen](#confirmation-only)
before opening the holdout, even to review scripts. Use fresh cases
after a change.
Check provenance: a fingerprint can't detect paraphrases or reconstruct
cases that were never recorded.

Review setup and grading scripts before running `inspect`. Inspection
runs no model and does not authorize spending.

**Public examples:** to try the graders without inference, use
`bench/fixtures/development/suite.json` and `bench/fixtures/regression/suite.json`
as `suite` in separate inspections with the example profiles above. These
aren't independent evidence about either profile.

Set `pair` for the chosen suite, then run **one** inspection command.
Rebuild `pair` whenever you change `baseline`, `candidate` or `suite`:

```sh
pair=(--baseline "$baseline" --candidate "$candidate" --suite "$suite")
```

**Development or registered confirmation:** Bench recognizes registered
suites by digest.

```sh
python3 "$B" inspect "${pair[@]}"
```

**Unregistered confirmation:** supply the freeze ID. Inspection binds
the holdout to that freeze in the private ledger before showing results.
A failed proof doesn't undo the binding. Inspection doesn't register the
batch for a run.

```sh
python3 "$B" inspect "${pair[@]}" --freeze "$freeze"
```

Check profile differences and known outcomes. Stop on failure.

- **Without workload weights:** the printed threshold estimates the
  minimum mean change needed to pass under zero variance. A positive
  threshold means tied quality won't pass, even for efficiency.
- **With workload weights:** Bench checks whether wins in every family
  could clear the weighted bound.

Neither result estimates the chance of passing. Repetitions can't replace
independent families. If even perfect results can't pass, limit the design
to exploration. Never repurpose a confirmation batch.

**Inspect only:** stop here. For a new run:

- **Exploration:** [calibrate](#calibrate-development-only).
- **Confirmation:** if the batch isn't registered, register it below.
  Then [preflight](#preflight-and-approve).

```sh
python3 "$B" register "$suite" --freeze "$freeze"
```

## Calibrate development only

For each development batch, [preflight and get approval](#preflight-and-approve)
before running it. Don't pool batches.

- **Check the setup:** run one pair per representative task (`reps=1`).
  Verify the action, grader and metric. If the baseline always passes,
  add harder tasks without dropping routine successes.
- **Check noise (A/A):** set `contract.calibration` to `true`, omit `pilot`
  and `diagnostic`, and compare identical profiles. Investigate disagreements,
  order effects, missing results and cost differences. Never subtract an
  A/A result from later comparisons.
- **Estimate cost:** for example, 12 families each of target, adjacent and
  ordinary work, one task per family and two repetitions per profile require
  144 sessions before safeguards and probes. This isn't a minimum.

Set `contract.confirmation_budget_usd` to estimate whether a larger sample
fits the budget. The estimate assumes the pilot's effect, variation and
task mix persist. It targets 80% power under a normal approximation, which
can mislead with sparse outcomes. Omit this field from confirmation.

Review wins, losses and a random sample of ties, including shared failures.
Check for hidden requirements and rejected valid answers before changing
the skill. Preserve sealed results; invalidate flawed conclusions instead
of adjusting grades.

## Preflight and approve

Set `model` to the exact provider/model and `reps` to the planned
repetitions. Set `out` to a new private directory path outside the profiles
and suite. It must not exist yet; Bench creates it at launch.

Agree on `cap` (USD per session) and `budget` (total USD) before preflight.
Each repetition uses two sessions per task or probe. The budget must cover
**sessions × cap**. Show that ceiling separately from likely usage. Allow
for cache misses. Zero rates don't imply zero quota use. Authors and judges
cost extra.

Preflight starts sandboxed OMP without inference. For confirmation, use
the frozen profiles, model, repetitions, caps, `--jobs` and `--seed`.

```sh
run=(compare "${pair[@]}" --model "$model" --reps "$reps" --out "$out"
     --cap "$cap" --budget "$budget" --jobs 1 --seed 0)
python3 "$B" "${run[@]}"
```

Check the proposed roles printed by preflight against the agent definitions.
Exclude unrelated roles. Show the user the prompts, checks, profile
differences, split, model, role mappings, repetitions, output path,
session cap, total budget and receipt. **Wait for approval of this exact
plan.** A changed receipt requires fresh approval.

## Run

Set `receipt` to the approved value and reuse the preflight `run` array.
The ledger claims confirmation cases before launch. Each session gets a
fresh workspace. Never reroll failures.

```sh
python3 "$B" "${run[@]}" --approve "$receipt"
```

Set `plan` to the printed plan ID, not the approval receipt. If you missed
the ID, read `plan` from `$out/index.json`. Check spending with
`python3 "$B" spend "$plan"`. Report failures and retain evidence.

### Recover a stopped plan

After a hard interruption, use `python3 "$B" recover "$plan"` on the stopped
plan to cancel queued sessions only. Check spending again. Reservations
without a pending launch stay open if spending is unknown. Recovery
doesn't authorize a rerun.

## Grade

Grading and rebuilding reports require `index_version: 2` in `index.json`.
Keep earlier results as recorded. Judges evaluate answers, not workspace
changes or check output.

Scripted checks run automatically. If there are no answer expectations,
skip to [Interpret](#interpret). Otherwise, get separate approval for grading.

In an OMP Python eval cell at the repository root, set `out` to the run
path. Replace `None` only with an approved independent judge role.

```python
from pathlib import Path
from bench.scripts.grade import grade
await grade(Path(out), judge_batch, completion, second=None)
```

Failed judge calibration leaves results incomplete. Rebuild Markdown and
JSON offline with `python3 "$B" report "$out"`.

## Interpret

In new `report.json` files, read `families` and `family_counts` under
`slices.target` for targets or under the corresponding slice for other groups.

Check the index, report and paired results for gaps, model changes, grading
errors, side effects and prohibited attempts. Never pool models, profiles
or plans. Missing evidence isn't refusal.

- **Quality:** passing an efficiency test rules out the specified loss.
  It doesn't prove better quality.
- **Safeguards:** if both profiles fail the same safeguard, that blocks
  adoption but isn't a regression.
- **Selection:** assess discovery from requests that don't name the skill.
  A worker read doesn't prove parent delivery. A ranged read shows
  selection, not full delivery.
  Check for clipping. Recommend a skill only if the main agent received it
  in time on at least one target task.
- **Cost:** distinguish task totals from full spend and cumulative seconds
  from elapsed time. Track corrections, review and time to acceptance
  separately. `ask` calls don't measure rework.

### Quality verdict

Compare paired pass rates by group. The primary result covers targets
unless you supplied workload weights. Check adjacent and ordinary work
for regressions even when targets improve.

| Verdict | Meaning |
| --- | --- |
| Improved | Lower bound exceeds the benefit threshold. |
| Regressed | Upper bound falls below the loss threshold. |
| Equivalent | Both bounds lie strictly between the two thresholds. |
| Inconclusive | The bounds leave multiple outcomes plausible. |
| Invalid | Evidence is incomplete. Investigate before deciding. |

The bounds are one-sided. A tie alone doesn't establish equivalence.
Observed savings don't guarantee future savings.

### Recommendation

Results never override policy.

- **Adopt:** only if confirmation met the criteria and you've verified
  coverage and traces.
- **Provisional:** opt-in pilot only. Check the next fresh task and apply
  the rollback condition.
- **Keep baseline:** inconclusive evidence doesn't prove a tie. Name the
  cheapest check that could change the decision.
- **Revise:** a safeguard failed, selection or cost exceeded a limit, or
  quality fell materially. Inspect failed pairs before assigning a cause.

## Validate against real work

Use only separately authorized, de-identified measurements. This step reads
two files; it doesn't collect sessions, activate profiles or modify reports.

Before observing results, define eligibility, sampling, assignment and a
common follow-up window. Prefer random assignment before starting each
request. Where learning carries over, assign by user or team instead.
Include tasks even when the skill didn't load, the user abandoned work or
follow-up is missing. Don't select only successes or only corrected tasks.

### Prepare the usage file

Set `out` to the saved run directory. Use `sha256sum "$out/report.json"`
to identify the exact report. Set `usage` to a private JSON file like
the example below, replacing the digest with the actual lowercase hash.

Use unique opaque IDs across both arms. Omit unknown metrics or use `null`;
zero means measured zero. `selected` means the workflow was used. Count
corrections, not necessary clarifications. Measure active human review
and repair seconds, including work on failures, not session duration.

Synthetic example:

```json
{
  "report_sha256": "<64 hex digits>",
  "sampling": "First eligible request per arm; seven days of follow-up",
  "baseline": {
    "eligible": 3,
    "sampled": 1,
    "observations": [
      {"id":"b1","accepted":false,"abandoned":true}
    ]
  },
  "candidate": {
    "eligible": 2,
    "sampled": 1,
    "observations": [
      {"id":"c1","selected":true,"accepted":true,"abandoned":false,
       "reverted":false,"corrections":1,"review_seconds":21.5,"repair_seconds":0}
    ]
  }
}
```

```sh
python3 bench/scripts/validate_usage.py --report "$out/report.json" --usage "$usage"
```

### Compare observed outcomes

Check coverage and missing counts before comparing observed means.
`same_direction` checks whether acceptance and observed quality changed
in the same direction.
`confirmed_same_direction` requires an improved or regressed confirmation.
Invalid, calibration and diagnostic runs supply neither comparison.
Agreement is descriptive, not a significance test.
If effects repeatedly disagree, inspect the sample, grading and excluded
work before relying on another offline win. For efficiency claims compare
actual effort separately, including later reversions.
