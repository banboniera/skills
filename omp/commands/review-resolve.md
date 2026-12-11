---
description: Settle one existing review or council report, fix confirmed findings, and answer each with proof.
argument-hint: "[source or latest] [focus]"
---

# Review resolve

Answer every finding in one existing review with proof. Use this procedure
instead of `receiving-code-review` for this invocation.

Arguments: {{ args | tojson }}

## Select one review

- If the entire input is `security`, `correctness`, `performance`, or
  `failing tests` (quoted or unquoted), use it as focus alone. If this could
  also be a report name, ask which the user meant. Otherwise the first
  argument selects a report by
  title, review reference, or saved file (`@path` or `path`). Quote sources
  with spaces. Omit the source or use `latest` for the latest review or council
  report with findings in this conversation. Use `latest <focus>` for other
  focus-only calls. Focus orders, never filters; `failing tests` puts findings
  confirmed by a failing check first.
- Use the full selected review, including amendments and actionable unnumbered
  findings. Use a council's consolidated report by default. For a split
  review without a consolidation, gather all parts of that request. Pause
  repairs in progress and wait for pending parts of the selected review.
  Review requests, progress summaries and advisor notes the user has not
  adopted as findings do not qualify.
- Missing or pending parts need evidence (e.g. a cut-off file or “part 1 of
  2”); numbering gaps alone are not evidence. If a known part cannot be
  recovered or an explicit source is unreadable or ambiguous, ask for the
  exact report without falling back. If the explicit report has no findings
  or no default report qualifies, say so. In either case stop without
  starting a review.

## Judge the entire ledger before edits

Record each original finding, its claims, verdicts and proof, proposed repair,
duplicates or dependencies, and decisions or approvals needed. Finish the
entire ledger before editing code or tests or dispatching implementation.
Use isolated probes and explicitly read-only investigation assignments.
Before any probe, check, wrapper or worker call that can perform a gated
action, apply the approval requirements below. Plan regression, parity and
final checks in the ledger. Judge unfinished repairs
against the pre-repair code; preserve that baseline before changing anything
else it needs. An existing repair still needs proof and applicable approval.

Judge each claim separately from its suggested remedy. Keep independent
subclaims in their original row and link duplicate rows to shared proof.

- **True:** show the reachable scenario, actual outcome and independently
  grounded expected result, or prove the asserted non-behavioral fact.
- **False:** cite what rules it out. A passing stress test cannot disprove a race.
- **Already fixed:** cite the existing correction and proof it works.
- **Undetermined:** name the missing evidence or user decision that would settle
  the claim. A confirmed claim with a blocked fix is **true, held**.

## Settle decisions before implementation

Assess each proposed repair's impact against the base of the reviewed change
and known consumer contracts. A branch-only change with no existing consumer
contract doesn't require approval just because it changes behavior. Breaking
an existing contract does, even when restoring the intended behavior (e.g.
changing a published `400` to `409`). Also get approval before changing another
repo or irreversibly rewriting or deleting existing data. The gate applies to
the first call that can make the change, including probes, checks, wrappers
and delegated work.

If user decisions remain, make one `ask` call before editing or dispatching
implementation: one group per decision with evidence, exact choices and
consequences, and **Leave unresolved**. Only explicit chat approval or a
submitted `User answers:` result authorizes the exact change and scope it
covers. An explicit decline holds only that item and dependent edits. An
unanswered group, timeout, cancellation or unavailable form leaves the
decision open: report the ledger and blockers without making even independent
fixes.

## Fix and verify

Fix confirmed, cleared findings at the root and cover every verified occurrence.
Fix verified related defects in code you touch under the same evidence and
approval rules; report unrelated defects. Reevaluate dependent fixes when their
blocker clears. If a new user decision surfaces, pause before further edits or
dispatch and apply the same gate within the one-call limit. If it stays open,
make no further edits; verify any changes already made and report the blocker.

For behavior bugs, observe the regression fail for the intended reason before
changing production code, then pass after. For a test gap, show the new test
detecting the named failure with an isolated negative control and passing on
correct code. Run targeted checks for changes and affected callers and show
parity for behavior-preserving repairs. Allow two correction-and-recheck
cycles per regression; if the repair still cannot land, withdraw only that
repair and report why. Run required project and user checks on the final
tree and rerun affected checks after corrections or withdrawals before
reporting a finding fixed.

## Answer the review

Name the source and count findings by outcome. Keep one row per original
finding in original order: **ID / priority | Finding | Verdict and action |
Proof or blocker**. Count a mixed row once and show each subclaim's outcome.
Give actual check results or why a check was not run. List related fixes,
rewrites, approved contract, repo or data changes, and incidental problems
separately. Answer here; leave changes unstaged and uncommitted unless the user
asks for a commit.
