---
description: Resolve review findings and fix confirmed issues.
argument-hint: "[latest | <source>]"
---

# Review resolve

Answer every finding in one existing review with proof.

Arguments: {{ args | tojson }}

## Select one review

Review requests, progress summaries and advisor notes the user has not
adopted as findings do not qualify.

- **No argument or `latest`:** select the most recent review or council
  report with findings in this conversation.
- **One explicit source:** accept a report title, review reference or saved
  file (`@path` or `path`). Quote sources with spaces.
- **Multiple arguments:** ask for one source and stop.

### Check the full review

Use the full selected review, including amendments and actionable
unnumbered findings. For a council, default to the consolidated report.
For a split review without a consolidated report, gather all parts of
that request.

Missing or pending parts need evidence, such as a truncated file or
“part 1 of 2”. Numbering gaps alone aren't evidence.

- If parts are pending, **pause repairs in progress** and wait for them.
- If you can't recover a known part or the explicit source is unreadable
  or ambiguous, **ask for the exact report and stop**. Don't substitute
  another report or start a review.
- If the explicit report has no findings or no default report qualifies,
  **say so and stop**. Don't start a review.

## Judge the entire ledger before edits

Complete the ledger before editing code or tests or dispatching implementation.

Before any probe, check, wrapper or worker call that can perform an
action requiring approval, apply the approval rules below. Use isolated
probes and explicitly read-only investigation assignments.

Judge unfinished repairs against the pre-repair code. Preserve that
baseline before making further changes that could affect the comparison.
An existing repair still needs proof and applicable approval.

For each original finding, record claims, verdicts, proof, proposed repair,
duplicates or dependencies, and required decisions or approvals. Plan
regression, parity and final checks in the ledger.

### Verdicts

Judge each claim separately from its suggested remedy. Keep independent
subclaims in their original row and link duplicate rows to shared proof.

- **True:** show the reachable scenario, actual outcome and independently
  grounded expected result, or prove the asserted non-behavioral fact.
  If the claim is confirmed but the fix is blocked, mark it **true, held**.
- **False:** cite what rules out the claim. A passing stress test cannot
  disprove a race.
- **Already fixed:** cite the existing correction and proof it works.
- **Undetermined:** name the missing evidence or user decision that would settle
  the claim.

## Settle decisions before implementation

Assess each proposed repair's impact against the base of the reviewed change
and known consumer contracts. Get any required approval before the first
call that can make the change, including probes, checks, wrappers and
delegated work.

- Breaking an existing contract requires approval even when restoring
  intended behavior (e.g. changing a published `400` to `409`).
- A branch-only change with no existing consumer contract doesn't require
  approval just because it changes behavior.
- Get approval before changing another repository or irreversibly
  rewriting or deleting existing data.

### User decisions

If user decisions remain, make one `ask` call before editing or dispatching
implementation. Use one group per decision. Include the evidence, exact
choices, their consequences and the **Leave unresolved** option in each group.

- **Open decision:** if any group is unanswered or the form times out, is
  cancelled or is unavailable, report the ledger and blockers. Make no
  fixes, even independent ones.
- **Explicit decline:** hold only that item and dependent edits.
- **Approval:** only explicit chat approval or a submitted `User answers:`
  result authorizes the exact change and scope it covers.

## Fix and verify

If a new user decision arises, pause before further edits or dispatch.
Follow **User decisions** above. If you already used the one `ask` call,
don't make another. If the decision remains open, stop editing, verify
any changes already made and report the blocker.

Fix the root cause of each confirmed, cleared finding. Cover every verified
occurrence. In code you touch, fix verified related defects under the same
evidence and approval rules. Report unrelated defects. Reevaluate dependent
fixes when their blocker clears.

### Verification by repair type

- **Behavior bugs:** establish the failure and its cause from existing
  evidence or a safe reproduction. After the last edit, verify the same
  case passes.
- **Test gaps:** show the new test detecting the named failure with an
  isolated negative control and passing on correct code.
- **Behavior-preserving repairs:** show parity.

Run targeted checks for changes and affected callers. Allow two
correction-and-recheck cycles per regression. If the repair still cannot
land, withdraw only that repair and report why.

Run required project and user checks on the final tree. After corrections
or withdrawals, rerun affected checks before reporting a finding fixed.

## Answer the review

Answer here. Name the source and count findings by outcome. Keep one row
per original finding in original order:
**ID / priority | Finding | Verdict and action | Proof or blocker**.

Count a mixed row once and show each subclaim's outcome. Give actual check
results or explain why a check wasn't run. List related fixes, rewrites,
approved contract, repository or data changes, and incidental problems
separately.

Leave changes unstaged and uncommitted unless the user asks for a commit.
