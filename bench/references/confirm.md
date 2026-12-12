# Confirm a gain

Use fresh evidence for release decisions. Never tune on confirmation cases.

## Before opening or creating cases

1. Choose enough independent task families to detect the minimum useful
   effect. Repeating one incident doesn't add independent evidence.
2. Fix the model, profiles, thresholds, repetitions and budgets.
   [Prepare the profiles](trials.md#prepare-the-profiles), then freeze the
   candidate. Save the printed ID as `freeze`. Keep both profiles unchanged
   until the decision.

   ```sh
   python3 "$B" freeze "$candidate"
   ```

## Build the held-out suite

1. Get approval before paying authors. Use a different model from the trial.
   Check authors' inputs, including automatic context. Exclude anyone exposed
   to the candidate, development results or grader feedback.
2. Have authors build a [suite](cases.md) from requirements, real workflows
   and fresh sources. Verify sources and checks without tailoring tasks.
3. Store the suite separately, e.g. under `confirm-1/`. Set `confirm` to
   `true` and `suite` to its JSON path. Don't pilot, narrow, edit or reuse
   the batch. Keep the report and spent batch even if a check fails.

Continue at [Verify offline](trials.md#verify-offline) for smoke,
registration, preflight and approval. A failed confirmation needs fresh
cases, not a retry.
