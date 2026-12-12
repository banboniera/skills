# Compare profiles

Bench compares two isolated OMP setups, not your live installation.
For a saved run, skip to [Interpret](#interpret). For a new comparison,
define the decision, [criteria](cases.md#decision-criteria), model, task
families, repetitions and budget before seeing results. Keep journals,
patches, grades and profiles private. Never bypass isolation.

## Prepare the profiles

Requires Linux, bubblewrap, Python 3.14+ and OMP. From the repository root,
set the paths to the runner and both profile files. Example:

```sh
B=bench/scripts/bench.py
baseline=bench/profiles/base.json
candidate=bench/profiles/author.json
```

Use trusted, sanitized inputs. Inspect extensions. Exclude symlinks,
credentials, answers and overlapping destinations. `files` maps sandbox
destinations to sources relative to the profile JSON. `agent/` is the
isolated OMP home. `project/` adds files without replacing fixtures.
Include shared settings and neighboring skills on both sides.

```json
{
  "files": {
    "agent/skills/council": "../../skills/council",
    "project/AGENTS.md": "./policy.md"
  },
  "tools": ["read", "grep", "glob", "find"]
}
```

- **Skill edit:** map a frozen copy of the shipped skill and the candidate
  to the same destination. For removal, omit it from the candidate. Test
  additions and removals separately.
- **Built-in tools:** set `tools` on both sides. `[]` means no tools.
  Restricted mode disables extensions and integrations. Omit `tools` on
  both sides to test defaults, agent config, custom tools or extensions.
  Mixing modes changes more than one tool.
- **Isolation:** memory, network and credentials are isolated. Computer,
  LSP, advisor, archive, model fallback and persistent memory are off.
  Don't test settings these overrides mask. Routing probes use a fixed
  read-only toolset. Use behavior cases for actual toolsets.

## Prepare the suite

- **Development:** build a [suite](cases.md) outside the profiles. Set
  `suite` to its JSON path. Get approval before paying case authors.
- **Confirmation:** follow [Confirm a gain](confirm.md) now. Freeze before
  opening or creating held-out cases. Return here for smoke.

Inspect setup and grading scripts before executing them.

## Verify offline

```sh
pair=(--baseline "$baseline" --candidate "$candidate" --suite "$suite")
python3 "$B" smoke "${pair[@]}"
```

Check the profile differences and scripted checks against known outcomes.
Smoke runs no model and measures no improvement. Stop on failure.
For confirmation only, register the verified suite once:

```sh
python3 "$B" register "$suite" --freeze "$freeze"
```

## Preflight and approve

Set `model` to the exact provider/model and `out` to a new private directory
outside profiles and suites. Set `cap` to USD per session and `budget` to
total USD. Allow for the next request at cache-miss rates. Budget two
sessions per case or query per repetition. Authors and judges cost extra.

Preflight starts sandboxed OMP without inference:

```sh
run=(compare "${pair[@]}" --model "$model" --reps 3 --out "$out"
     --cap "$cap" --budget "$budget")
python3 "$B" "${run[@]}"
```

Show the prompts, checks, differences, split, model, repetitions, output
path, caps and receipt. **Stop until the user approves this exact plan.**
A changed receipt requires fresh approval.

## Run

Set `receipt` to the approved value. Each session gets a fresh workspace.
The ledger claims confirmation cases before launch. Never reroll failures.

```sh
python3 "$B" "${run[@]}" --approve "$receipt"
```

Set `plan` to the printed plan ID. Check spend with
`python3 "$B" spend "$plan"`. Report failures and retain the evidence.

## Grade

Scripted checks run automatically. For answer expectations, get separate
approval before grading. In an OMP Python eval cell at the repository root,
set `out` to the run path. Optionally replace `None` with an approved
independent judge role.

```python
from pathlib import Path
exec(read('bench/scripts/grade.py:raw'))
await grade(Path(out), judge_batch, completion, second=None)
```

After grading, rebuild Markdown and JSON offline with
`python3 "$B" report "$out"`. Failed calibration leaves the result incomplete.

## Interpret

Check the index, report and paired evidence for gaps, model changes,
grading errors, side effects and prohibited attempts. Never pool models,
profiles or plans. Verify what the deciding role received. A worker read
isn't a parent read. Missing evidence isn't refusal. Check natural discovery
before using explicit loading to distinguish routing from content problems.

Development results are exploratory. Failed gates block adoption.
Incomplete or inconclusive doesn't mean equal. Recommend deployment only
when independent confirmation meets the goal, routing requirements and
critical checks. A weak result doesn't cancel a policy requirement.
