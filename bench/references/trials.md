# Compare profiles

Keep journals, patches, grades and profiles private. For a saved run,
[interpret](#interpret) without rerunning or regrading. For real work,
[compare authorized measurements](#validate-against-real-work) only.

Set [decision criteria](cases.md#decision-criteria) and task families first. For
development, [verify offline](#verify-offline) before paying for trials. For
confirmation, [freeze](#confirmation-only) before creating or opening cases and
register the sealed batch before inspection.

## Project storage

Use Bash on Linux with bubblewrap, Bun 1.5 and OMP. Install the pinned packages
with `bun install --frozen-lockfile` at the root of the skills checkout.
Preflight requires the OMP CLI version to match the pinned SDK. Run comparisons
from the **project being evaluated**, even when Bench is installed elsewhere.
Initialize storage only when saving work:

```sh
bench_dir=$(realpath "$(realpath skill://harness-review)/../../bench")
runtime=(bun --no-install --no-env-file --config="$bench_dir/../bunfig.toml")
bench() { "${runtime[@]}" "$bench_dir/scripts/bench.ts" "$@"; }
store=$("${runtime[@]}" "$bench_dir/scripts/init.ts") || exit 1
```

Reuse relevant development work under `$store/<subject>/`:

- `profiles/` for profiles and variants, with relative source paths.
- `cases/` for development suites, fixtures and graders. Keep fresh confirmation
  batches separate in `confirm-<id>/` after freezing.
- `runs/<run-id>/` for each new output, including its reports. Never overwrite a
  run or move a sealed run to reuse it.

Use temporary directories only for disposable execution. Keep shared examples in
the Bench installation; publish only deliberately sanitized fixtures. Report the
saved paths.

## Prepare the profiles

These public profiles both include Council; the candidate adds skill-author. To
test adding harness-review instead, compare `author.json` with `both.json`.

```sh
baseline="$bench_dir/profiles/base.json"
candidate="$bench_dir/profiles/author.json"
```

Review extensions. Use trusted inputs without secrets, answers, symlinks or
overlapping destinations. Map sandbox destinations to sources relative to the
profile JSON. `agent/` is the OMP home. `project/` adds files without replacing
fixtures. Keep unrelated settings and neighboring skills identical.

```json
{
  "files": {
    "agent/skills/council": "../../skills/council",
    "project/AGENTS.md": "./policy.md"
  },
  "tools": ["read", "grep", "glob", "find"]
}
```

- **Skills:** map both versions to the same destination. Omit additions from the
  baseline and removals from the candidate. To test redundancy, compare the
  baseline separately with the revision and with no skill on the same
  development tasks. Confirm only the chosen change.
- **Tools:** set `tools` on both profiles to restrict built-ins and disable
  extensions and integrations. `[]` means no tools. Omit it on both to test
  defaults, agent configuration, custom tools or extensions.
- **Isolation:** Bench disables Computer, LSP, advisor, archive, model fallback
  and persistent memory. Probes use fixed read-only tools. Profile directory
  copies skip nested `.bench` folders. Keep the suite, temporary snapshots and
  output under a masked home or temporary directory, outside tool mounts. Bench
  rejects trial-visible paths. Git ignores and read-only mounts don't hide other
  private files. Stop if isolation exposes answers or prevents testing the
  change.

## Prepare the suite

Keep suites outside profiles. For selection, test unnamed requests before
explicit invocation. Pay authors only with approval and stay within the approved
budget and isolation boundary.

For development, [build the suite](cases.md), set `suite` to its JSON path and
[verify offline](#verify-offline). Check drafts independently. Use structured
output for drafts, not trials measuring natural replies, tool choice or routing.

### Confirmation only

Describe the sample without prompts or answers. Choose tolerances for the actual
decision, not to make a small sample pass. This example allows a five-point loss
on routine and adjacent work:

```json
{
  "contract": {
    "behavior": "Fix the reported problem without breaking other work",
    "min_effect": 0.05,
    "max_quality_loss": 0.05,
    "max_cost_ratio": 1.1,
    "bound": "bernstein"
  },
  "families": { "target": 200, "ordinary": 400, "adjacent": 400, "critical": 5 }
}
```

A count means one case per family; `[2,1,1]` means four cases across three
families. For skills add `skill` and the [routing contract](cases.md#routing).
For automatic selection add probe counts, e.g.
`"routing": {"positive": 20, "negative": 20}`. Use the same contract in the
sealed suite.

Set `design` to the file path. Choose
[model, repetitions and caps](#preflight-and-approve). Use the same `--jobs` and
`--seed` for freeze and comparison.

```sh
bench freeze --design "$design" \
  --baseline "$baseline" --candidate "$candidate" --model "$model" \
  --reps "$reps" --cap "$cap" --budget "$budget" --jobs 1 --seed 0
```

Save the last line as `freeze`. A candidate-only freeze doesn't qualify. Use the
same engine and environment for one full batch. Check warnings **before
authoring**: if all ties would block adoption on a group you expect to preserve,
reconsider the design or stay exploratory. More repetitions don't add
independent families.

#### Choose authors and seal the batch

Use authors whose models differ from the main and worker models. Check all
inputs, including automatic context. Exclude anyone who saw the candidate,
development results or grader feedback. Derive fresh cases from requirements and
real workflows. Verify sources and checks without tailoring tasks.

Store the [suite](cases.md) separately, e.g. in `confirm-1/`. Set `confirm` to
`true` and `suite` to its JSON path. Register once, before inspection:

```sh
bench register "$suite" --freeze "$freeze"
```

Registration binds the freeze, file tree and cases permanently. It doesn't
approve spending. Never pilot, narrow, edit or reuse the batch. Even if a proof
fails, keep the evidence and start over with a new freeze and fresh cases.

## Verify offline

Review setup and grading scripts. Inspect development or registered confirmation
cases without inference or spending approval. For public examples, set `suite`
to `$bench_dir/fixtures/development/suite.json`,
`$bench_dir/fixtures/regression/suite.json` or
`$bench_dir/fixtures/decisions/suite.json`. They exercise graders, not profile
effectiveness. Never use them for confirmation.

Rebuild `pair` whenever any input changes:

```sh
pair=(--baseline "$baseline" --candidate "$candidate" --suite "$suite")
bench inspect "${pair[@]}"
```

For a cancellable OMP job, submit `/bench --inspect` followed by one JSON object
with `baseline`, `candidate` and `suite` paths. Resolve paths from the project;
use literal values, not shell variables. Job results return to the session and
can start an assistant turn. For fully offline inspection, use the Bash command
above.

Inspection prepares fixtures and runs setup on both profiles, including cases
graded only by answer. Review setup commands before inspection.

Check differences, provenance and known outcomes. Fingerprints can't detect
paraphrases or unrecorded cases. Fix and reinspect only development cases. Stop
on failure or if inspection was the only request.

Feasibility checks assume zero variance for the minimum target gain or unanimous
wins for weighted groups. Neither estimates the chance of passing. Never
repurpose a confirmation batch.

For exploration, [calibrate](#calibrate-development-only) as needed. For
confirmation, [preflight](#preflight-and-approve).

## Calibrate development only

Before costly development runs, check the inspected suite's answer proofs. Get
separate approval for paid calibration. Show the user the command with the
actual path. They submit it and confirm the judges in OMP's TUI:

```text
/bench --calibrate {"suite":"path/to/development/suite.json"}
```

Use the planned judge setup. For an independent second judge, add
`"second":"@role"` and `"models":["provider/main","provider/worker"]` with all
planned model IDs. Otherwise uncertain answers remain unresolved.

`checked` counts expectations across declared reply paths (zero means no answer
checks). Resolve `issues` with references, alternatives or wrong answers before
launch. A disagreement can be a bad example or judge error, not an agent
failure. This saves no grades and can't predict agreement on real answers.
[Grading](#grade) needs separate approval and recalibrates on observed paths.

[Preflight and get approval](#preflight-and-approve) for each batch. Don't pool
results.

- **Check the setup:** run one pair per representative task (`reps=1`). Verify
  the action, grader and metric. If the baseline always passes, add harder tasks
  without dropping routine successes.
- **Check noise (A/A):** set `contract.calibration` to `true`, omit `pilot` and
  `diagnostic`, and compare identical profiles. Investigate disagreements, order
  effects, missing results and cost differences. Never subtract an A/A result
  from later comparisons. Use a fixed seed for randomized pair order. Compare
  cache reads and writes by arm and task group alongside total tokens, time and
  USD. If only cache reuse differs, don't attribute the price gap to the change.

Review wins, losses and a random sample of ties, including shared failures.
Check for hidden requirements and rejected valid answers before changing the
skill. Invalidate flawed conclusions; don't adjust sealed grades.

## Preflight and approve

Set `model` to the exact provider/model and `reps` to the planned repetitions.
Set `out` to a new private directory path outside the profiles and suite. It
must not exist yet; Bench creates it at launch.

Agree on `cap` (USD per session) and `budget` (total USD) before preflight. Each
repetition uses two sessions per task or probe. The budget must cover **sessions
× cap**. Show this reservation separately from likely usage. It isn't a hard
provider billing limit. Use a provider-side limit if one is required. Zero rates
don't imply zero quota use. Authors and judges cost extra.

Allow for long conversations and concurrent workers. Each request reserves the
highest listed input or cache rate per request byte, plus room for at least
1,024 output tokens (or the requested limit if lower). Bench reduces the output
limit to fit. A prompt stopped by insufficient room counts as cap exhaustion
even if actual spend is lower. Native Google requests are limited to 65,536
output tokens to avoid separately billed continuations.

The host gateway uses the exact catalog model, never a fallback chain. An
unverifiable response fails the trial and leaves the reservation open, even if
another model in the same plan could have answered. Bench excludes unknown or
variable prices and models that require live reasoning probes. For custom
providers, configure the provider type or thinking controls before preflight.

Preflight starts sandboxed OMP without inference. The receipt and freeze cover
each selected model's destination and rates. For confirmation, use the frozen
profiles, model, repetitions, caps, `--jobs` and `--seed`.

```sh
run=(compare "${pair[@]}" --model "$model" --reps "$reps" --out "$out"
     --cap "$cap" --budget "$budget" --jobs 1 --seed 0)
bench "${run[@]}"
```

For an OMP preflight job, submit `/bench --compare` with the same JSON fields as
`--inspect` plus `model`, `out`, `reps`, `cap`, `budget`, `jobs` and `seed`. Use
strings for exact USD amounts. Omit the receipt.

Check the proposed roles printed by preflight against the agent definitions.
Exclude unrelated roles. Show the user the prompts, checks, profile differences,
split, model, role mappings, repetitions, output path, session cap, total budget
and receipt. **Wait for approval of this exact plan.** A changed receipt
requires fresh approval.

## Run

Show the user `/bench --run` with the exact preflight JSON plus
`"receipt":"..."` set to the full receipt. They must submit and confirm the
batch in OMP's TUI. Check the paths, model, repetitions, job count, seed, USD
caps and receipt. Bench recomputes the receipt before spending. This approval
doesn't cover grading.

The ledger claims confirmation cases before launch. Each session gets a fresh
workspace. Never reroll failures. Monitor `proc://<id>` or stop with
`/jobs kill <id>`. Cancellation can't undo charges; check the ledger.

Set `plan` to the printed plan ID, not the approval receipt. If you missed the
ID, read `plan` from `$out/index.json`. Check spending with
`bench spend "$plan"`. Report failures and retain evidence. A missing charge or
zero with no usage on a priced request leaves the reservation open. Don't count
it as measured spend or savings. This includes provider errors without usage,
even if no text arrived. Bench blocks further requests on that grant, including
automatic retries. A transient error can therefore leave a confirmation pair
incomplete. This isn't cap exhaustion.

If a charge exceeds its hold, Bench records the charge and stops launching
queued sessions. Already launched sessions can still incur charges.

### Recover a stopped plan

After a hard interruption, use `bench recover "$plan"` on the stopped plan to
cancel queued sessions only. Check spending again. Reservations without a
pending launch stay open if spending is unknown. Recovery doesn't authorize a
rerun.

## Grade

Grading and rebuilding require `index_version: 3` and an unchanged plan matching
the receipt in `index.json`. Preserve the original index when moving a run. Keep
earlier results as recorded. Scripted checks run automatically. Without answer
expectations, skip to [Interpret](#interpret).

Get separate approval for paid grading. Judges see the task, prior prompts,
delivered replies and answer, not workspace changes or check output. Only
results matching a planned case, arm and repetition qualify. Bench checks that
completed answers are readable before requesting any judgments.

Show the user the command with the actual run directory. Add `"second":"@role"`
only for an independent second judge on uncertain scores. The user submits the
command and confirms the judges in OMP's TUI. This recalibrates on observed
paths and writes `grades.json`:

```text
/bench --grade {"out":"path/to/run"}
```

Both judging commands use OMP's judge role. Verify the displayed destinations
may receive the blinded evidence. Bench doesn't switch to another judge on
failure. Judging isn't covered by the comparison budget or available in a
session with an OMP cost cap.

Bench skips a second judge known to share a vendor with the primary judge, trial
model or workers. Failed calibration leaves the affected judgments unresolved.
Rebuild Markdown and JSON offline with `bench report "$out"`. If a graded answer
or conversation has changed, the report marks the grade stale. Older verdicts
without an answer digest are incomplete. Check the original evidence before
requesting fresh grading approval.

## Interpret

Start with the recommendation, reason and next action. In **Paired tasks**,
follow links to results, grades and answers. Check model changes, grading
errors, prohibited attempts and side effects. A known failure still blocks a
safeguard when another verdict is missing. A gap in the main session journal
invalidates a trial even if its checks passed. Incomplete pairs can't establish
a gain. Missing evidence isn't refusal.

In `report.json`, check `slices` → group → `families` and `family_counts` for
wins, losses and ties, and `group_costs` for resource and cache totals. Never
pool models, profiles or plans.

- **Quality:** passing an efficiency test rules out the specified loss. It
  doesn't prove better quality.
- **Safeguards:** a shared failure blocks adoption but isn't a regression.
- **Selection:** use unnamed requests. Check for clipping. A ranged read shows
  selection, not full delivery. A worker read doesn't prove parent delivery.
  Require timely main-agent delivery on at least one target before recommending
  a skill.
- **Cost:** separate task totals from full spend and cumulative seconds from
  elapsed time. Track corrections, review and time to acceptance separately.
  `ask` calls don't measure rework.

### Quality verdict

Compare paired pass rates by group. The primary result covers targets unless you
supplied workload weights. Check adjacent and ordinary work for regressions even
when targets improve.

| Verdict      | Meaning                                              |
| ------------ | ---------------------------------------------------- |
| Improved     | Lower bound exceeds the benefit threshold.           |
| Regressed    | Upper bound falls below the loss threshold.          |
| Equivalent   | Both bounds lie strictly between the two thresholds. |
| Inconclusive | The bounds leave multiple outcomes plausible.        |
| Invalid      | Evidence is incomplete. Investigate before deciding. |

The bounds are one-sided. A tie alone doesn't establish equivalence. Observed
savings don't guarantee future savings.

### Recommendation

Results never override policy.

- **Confirmation criteria met** (`adopt`): verify coverage and traces. The user
  decides whether to adopt.
- **Eligible for an opt-in pilot** (`provisional`): get approval, check the next
  fresh task and apply the rollback condition.
- **Keep baseline:** inconclusive evidence doesn't prove a tie. Name the
  cheapest check that could change the decision.
- **Revise:** a safeguard failed, selection or cost exceeded a limit, or quality
  fell materially. Inspect failed pairs before assigning a cause.

## Validate against real work

Use only separately authorized, de-identified measurements. This step reads two
files; it doesn't collect sessions, activate profiles or modify reports.

Before observing results, define eligibility, sampling, assignment and a common
follow-up window. Prefer random assignment before starting each request. Where
learning carries over, assign by user or team instead. Include tasks even when
the skill didn't load, the user abandoned work or follow-up is missing. Don't
select only successes or only corrected tasks.

### Prepare the usage file

Set `out` to the saved run directory. Use `sha256sum "$out/report.json"` to
identify the exact report. Set `usage` to a private JSON file like the example
below, replacing the digest with the actual lowercase hash.

Use unique opaque IDs across both arms. Omit unknown metrics or use `null`; zero
means measured zero. `selected` means the workflow was used. Count corrections,
not necessary clarifications. Measure active human review and repair seconds,
including work on failures, not session duration.

Synthetic example:

```json
{
  "report_sha256": "<64 hex digits>",
  "sampling": "First eligible request per arm; seven days of follow-up",
  "baseline": {
    "eligible": 3,
    "sampled": 1,
    "observations": [{ "id": "b1", "accepted": false, "abandoned": true }]
  },
  "candidate": {
    "eligible": 2,
    "sampled": 1,
    "observations": [
      {
        "id": "c1",
        "selected": true,
        "accepted": true,
        "abandoned": false,
        "reverted": false,
        "corrections": 1,
        "review_seconds": 21.5,
        "repair_seconds": 0
      }
    ]
  }
}
```

```sh
bench usage --report "$out/report.json" --usage "$usage"
```

### Compare observed outcomes

Check coverage and missing counts before comparing observed means.
`same_direction` checks whether acceptance and observed quality changed in the
same direction. `confirmed_same_direction` requires an improved or regressed
confirmation. Invalid, calibration and diagnostic runs supply neither
comparison. Agreement is descriptive, not a significance test. If effects
repeatedly disagree, inspect the sample, grading and excluded work before
relying on another offline win. For efficiency claims compare actual effort
separately, including later reversions.
