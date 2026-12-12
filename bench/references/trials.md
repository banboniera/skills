# Compare profiles

Keep journals, patches, grades and profiles private. For a saved run,
[interpret](#interpret) without rerunning or regrading.

Define the decision, [criteria](cases.md#decision-criteria) and task families.
Compare isolated profiles, never the live setup.

## Prepare the profiles

Requires Linux, bubblewrap, Python 3.14+ and OMP. Run from the repository
root. This example adds **skill-author**; both profiles include Council.
Substitute the profiles for your comparison.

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

Get approval before paying authors. Store suites outside profiles. To diagnose
selection, observe unnamed requests before testing explicit invocation.

For development, [build the suite](cases.md), set `suite` to its JSON path
and [verify offline](#verify-offline).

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

```sh
python3 "$B" freeze --design "$design" \
  --baseline "$baseline" --candidate "$candidate" --model "$model" \
  --reps "$reps" --cap "$cap" --budget "$budget" --jobs 1 --seed 0
```

Save the final output line as `freeze`. Register one batch per new freeze.
Keep the planned environment unchanged and evaluate the full sample once.
Use the same `--jobs` and `--seed` on comparison. Previously issued
candidate-only freezes remain usable under their original rules. Report
them as legacy evidence, not as fully preregistered experiments.
Unregistered confirmations require their freeze ID for inspection.
Inspection binds the holdout to that freeze in the private ledger before
showing results. It does not launch a trial or authorize spending. Do not
inspect a holdout until the design is final; use fresh cases after a change.
Registered suites are recognized by digest. Legacy IDs select the original
proof rules. Continue to review provenance: a fingerprint cannot detect
paraphrased cases or reconstruct unrecorded historical cases.

Use authors whose models differ from the main and worker models. Check all
inputs, including automatic context. Exclude anyone who saw the candidate,
development results or grader feedback. Derive fresh cases from requirements
and real workflows. Verify sources and checks without tailoring tasks.

Store the [suite](cases.md) separately, e.g. in `confirm-1/`. Set `confirm`
to `true` in the JSON and `suite` to its path. Don't pilot, narrow, edit or
reuse the batch. Keep failed batches and reports. Retry only with fresh cases.

## Verify offline

Review setup and grading scripts first. Inspection runs no model.

```sh
pair=(--baseline "$baseline" --candidate "$candidate" --suite "$suite")
# Development or an already registered confirmation:
python3 "$B" inspect "${pair[@]}"
# For an unregistered confirmation, run this instead:
python3 "$B" inspect "${pair[@]}" --freeze "$freeze"
```

To try the shipped examples without inference, use
`bench/fixtures/development/suite.json` and `bench/fixtures/regression/suite.json`
as `suite` in separate inspections with the example profiles above. These
are public grader checks, not independent evidence about either profile.

Check profile differences and known outcomes. Stop on failure. The printed
threshold estimates the mean change needed to pass, not the chance of passing.
A positive threshold means tied quality won't pass, even for efficiency.
If perfect results can't pass, explore only. Repetitions can't replace
independent families.

**Inspection ends here.** For exploration, [calibrate](#calibrate-development-only).
For confirmation, register once, then [preflight](#preflight-and-approve).

```sh
python3 "$B" register "$suite" --freeze "$freeze"
```

## Calibrate development only

Get approval for each batch. Don't pool batches.

- **Check the setup:** run one pair (`reps=1`) on representative tasks.
  Verify the action, grader and metric. If the baseline always passes,
  add harder tasks without dropping routine successes.
- **Check noise:** set `contract.calibration` to `true`, omit `pilot` and
  compare identical profiles. Investigate disagreements, order effects,
  missing results and cost differences. Never subtract an A/A result from
  later comparisons.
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

Set `model` to the exact provider/model, `reps` to the planned repetitions
and `out` to a new private directory outside the profiles and suite.

Agree on `cap` (USD per session) and `budget` (total USD) before preflight.
Each repetition uses two sessions per task or probe. The budget must cover
**sessions × cap**. Show that ceiling separately from likely usage. Allow
for cache misses. Zero rates don't imply zero quota use. Authors and judges
cost extra.

Preflight starts sandboxed OMP without inference:

```sh
run=(compare "${pair[@]}" --model "$model" --reps "$reps" --out "$out"
     --cap "$cap" --budget "$budget" --jobs 1 --seed 0)
python3 "$B" "${run[@]}"
```

Check proposed roles against agent definitions. Exclude unrelated roles.
Show the prompts, checks, profile differences, split, model, role mappings,
repetitions, output path, caps and receipt. **Wait for approval of this exact
plan.** A changed receipt requires fresh approval.

## Run

Set `receipt` to the approved value. The ledger claims confirmation cases
before launch. Each session gets a fresh workspace. Never reroll failures.

```sh
python3 "$B" "${run[@]}" --approve "$receipt"
```

Set `plan` to the printed plan ID. Check `python3 "$B" spend "$plan"`.
Report failures and retain evidence.

After a hard interruption, use `python3 "$B" recover "$plan"` on the stopped
plan to cancel queued sessions only. Check spend again. Started and legacy
reservations remain open if spend is unknown. Recovery doesn't authorize a rerun.

## Grade

Scripted checks run automatically. Without answer expectations, skip to
[Interpret](#interpret). Otherwise get separate grading approval. In an OMP
Python eval cell at the repository root, set `out` to the run path. Replace
`None` only with an approved independent judge role.

```python
from pathlib import Path
exec(read('bench/scripts/grade.py:raw'))
await grade(Path(out), judge_batch, completion, second=None)
```

Rebuild Markdown and JSON offline with `python3 "$B" report "$out"`.
Failed judge calibration leaves results incomplete. Keep unversioned reports
as recorded; they can't be rescored.

## Interpret

Check the index, report and paired results for gaps, model changes, grading
errors, side effects and prohibited attempts. Never pool models, profiles
or plans. Missing evidence isn't refusal.

- **Quality:** passing an efficiency test rules out the specified loss.
  It doesn't prove better quality.
- **Safeguards:** a failure on both sides blocks adoption but isn't a regression.
- **Selection:** use unnamed requests for discovery. A worker read doesn't
  prove parent delivery. A ranged read shows selection, not full delivery.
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
| Improved | Lower bound exceeds the benefit margin. |
| Regressed | Upper bound falls below the loss threshold. |
| Equivalent | Both bounds fall inside the margin. A tie alone isn't enough. |
| Inconclusive | The bounds leave multiple outcomes plausible. |
| Invalid | Evidence is incomplete. Investigate before deciding. |

The bounds are one-sided. Observed savings don't guarantee future savings.

### Recommendation

- **Adopt:** confirmation met the criteria. Verify coverage and traces.
- **Provisional:** opt-in pilot only. Check the next fresh task and apply
  the rollback condition.
- **Keep baseline:** inconclusive evidence doesn't prove a tie. Name the
  cheapest check that could change the decision.
- **Revise:** a safeguard failed, selection or cost exceeded a limit, or
  quality fell materially. Inspect failed pairs before assigning a cause.

Results never override policy.

## Validate against real work

Only use separately authorized, de-identified measurements. This step reads
two files; it doesn't collect sessions, activate profiles or modify reports.

Before observing results, define eligibility, sampling, assignment and a
common follow-up window. Prefer random assignment before starting each
request. Where learning carries over, assign by user or team instead.
Include tasks even when the skill didn't load, the user abandoned work or
follow-up is missing. Don't select only successes or only corrected tasks.

Use `sha256sum "$out/report.json"` to identify the exact saved report.
Set `usage` to a private JSON file like this synthetic example, replacing
the digest with the actual lowercase hash:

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

Use unique opaque IDs across both arms. Omit unknown metrics or use `null`;
zero means measured zero. `selected` means the workflow was used. Count
corrections, not necessary clarifications. Measure active human review
and repair seconds, including work on failures, not session duration.

```sh
python3 bench/scripts/validate_usage.py --report "$out/report.json" --usage "$usage"
```

Read coverage and missing counts before comparing observed means. The
`same_direction` field compares acceptance with the observed quality delta.
`confirmed_same_direction` requires an improved or regressed confirmation.
Invalid, calibration and diagnostic runs supply neither comparison.
Agreement is descriptive, not a significance test.
If effects repeatedly disagree, inspect the sample, grading and excluded
work before relying on another offline win. For efficiency claims compare
actual effort separately, including later reversions.
