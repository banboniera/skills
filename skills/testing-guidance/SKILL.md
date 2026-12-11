---
name: testing-guidance
description: Use to measure whether an omp skill, rule, command, agent definition or context file changes agent behavior for the better, with paired trials, trigger probes and rule-match tests.
---

# Testing guidance

Test whether the agent received the guidance before deciding, did better work, and stayed within the cost limit. These are separate findings.

For **saved results**, match the suite, arms and plan to the request, then read the report. Don't start another run. For **measurement only**, leave the guidance and suite unchanged unless asked to correct them.

```sh
T="$(realpath skill://testing-guidance/scripts/trials.py)"
```

1. **Define success before editing.** Record the shipped revision (`git rev-parse HEAD`), the behavior the user wants, the smallest worthwhile family gain (`min_effect`), the largest acceptable `max_cost_ratio`, and any routing counts required to ship. For new guidance compare `without` against `with`; for changes compare `old=<rev>` against `with`. The old arm restores all repo-backed guidance: verify the profiles match outside the target or report a whole-stack comparison. Test necessity against `without` in a separate plan.

2. **Build the suite.** Follow [cases.md](references/cases.md) for `.omp/evals/<name>/suite.json`. Use models other than the one under test. Split families evenly between local incidents and real-world sources; don't derive cases from earlier eval sets. Prove criteria distinguish a correct result from plausible wrong ones.

3. **Check for free.** Run `python3 "$T" check --suite <suite.json> --model <provider/id>` with the planned `--arm` arguments. Require `check ok`. For unused unpriced roles, give `check` and `plan` the same `--agent-dir` with only the required roles; leave host gateway credentials alone. Use the network-isolated sandbox for setup, checks and trials. If isolation, credentials or command guards block the work, report the block; don't bypass it.

4. **Fund and approve the whole operation.** Set `--cap` for the busiest session in either arm. The gateway must cover settled spend, outstanding holds, and the next request at cache-miss rates (serialized input bytes plus output allowance). Use catalog prices and the largest comparable prompt, tool results and call count. Leave room for history growth. A $0.11 bill does not mean a $0.50 cap can admit the next call.

   Count cases, routing probes, repetitions and detector controls at the full cap. Add the separate pilot, authoring, calibration, grading, confirmation and any retries to the user's total ceiling. The trial ledger does not cap external calls. If the operation won't fit, simplify the workload or reduce the design symmetrically before approval. Don't count on cache hits, drop controls, or lower a cap below what the workload needs.

   ```sh
   python3 "$T" plan --suite <suite.json> --model <provider/id> \
     --arm old=<rev> --arm with --reps <N> --cap <USD/session> --budget <USD>
   ```

   Show the plan, receipt and itemized costs in one `ask`. Only the user's reply to that plan authorizes spending, including through a subagent or judge. A general ceiling is not approval; don't delegate approval or treat an author's cases as approved. Record the reply with the same `plan` arguments plus `--receipt <receipt> --answer "<reply>"`. Changed inputs, model, caps, budget or design need a new plan and approval. Never pool results across plans.

5. **Pilot, then run.** On a dev suite, run the heaviest representative case in both arms: `run --plan <id> --out <pilot> --case <case> --reps 1`. Require both sessions to finish without a cap refusal or truncated answer. Compare their spend and time with the estimate. If the cap or fixture needs changing, replan before spending more. Do not pilot a sealed batch.

   Check `ledger --plan <id>` after the pilot settles. `left` must cover **every full-run session at its cap**. Start `python3 "$T" run --plan <id> --out <fresh-dir>` in the background with `notify: "^Cases done"`. The runner reserves the whole batch before launch; each session still enforces its own cap. Keep the guidance, suite and scripts fixed. Preserve exit statuses. On failure inspect the saved error before retrying only affected sessions, into a fresh directory, under explicit retry approval.

6. **Grade and report.** Use scripted checks for observable actions. For answer expectations, calibrate the judge on the reference and wrong answers. With approval for those calls, run this Python eval cell:

   ```python
   from pathlib import Path
   exec(read("skill://testing-guidance/scripts/grade.py"))
   await grade(Path("<run-dir>"), judge_batch, completion, second=second)
   ```

   Set `second` to a role on another vendor than the trial model, or `None`. Unresolved judgments remain incomplete. Run `python3 "$T" report <run-dir>` after grading.

7. **Interpret the evidence.** Read failing and discordant transcripts. A failed control, stop or proceed case blocks adoption unless its check was wrong; fix a bad check under a new plan. Late or missing delivery calls for fixing placement before judging the text. An invalid detector voids routing; an indirect load on a near miss is still a false load. If `without` touched the target, exclude that contaminated comparison. Incomplete evidence is not a pass; inconclusive evidence is not equivalence.

8. **Iterate only on dev evidence.** For a failure in two families or one real incident, make one change per [writing-guidance](skill://writing-guidance), recheck, and obtain approval to rerun both arms. Don't rerun unchanged inputs for a better score. Revert an iteration that didn't improve the agreed measure. Stop at the contract, iteration limit, or confirmation reserve. If `without` suffices, propose removing the guidance; only the user can drop their requirement.

9. **Confirm before claiming improvement.** Use [confirm.md](references/confirm.md) for a sealed batch run once. For a measurement-only request or a scripted incident regression, report **no confirmation**. A dev result is exploratory.

Quote the verdict from `report.md` and link it. Give the split, trial model, author independence, gate results, family wins/losses, delivery and routing counts, spend and time. Name changes, why iteration stopped, composition gaps, disputed criteria and what wasn't measured (including other models or unsupported judges). Don't generalize beyond the tested families.
