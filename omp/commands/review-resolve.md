---
description: Settle one existing review or council report, fix confirmed findings, and answer each with proof.
argument-hint: "[source or latest] [focus]"
---

# Review resolve

Settle every finding in one existing review. This procedure replaces
`receiving-code-review` for this invocation, even if the skill is loaded.

Arguments: {{ args | tojson }}

## Select one review

- The first argument can select a report by title, saved file (`@path` or
  `path`), or reference to the review itself. Quote a source with spaces.
  With no source or `latest`, use the latest review or council report with
  findings in this conversation. Before interpreting the first argument,
  recognize the entire input `security`, `correctness`, `performance`, or
  `failing tests` as focus alone (including unquoted `failing tests`). Ask
  if it also names a report. Use `latest <focus>` for other focus-only calls.
  Focus orders investigation without excluding findings; `failing tests`
  prioritizes findings confirmed by a failing check.
- Identify the complete selected review, including amendments and actionable
  unnumbered findings. By default, use a council's consolidated report, not
  its member answers. For a split code review with no consolidated report,
  collect the findings from all parts of that one review request, not just
  the last worker. Pause repairs in progress for the selected review; wait
  for its pending review parts.
  Stand-alone advisor notes, review requests, and progress summaries are
  not reviews.
- Treat the report as incomplete only on evidence that parts are missing or
  pending, such as a cut-off file, “part 1 of 2”, or a reviewer still running.
  Numbering gaps alone are not evidence; resolve the findings present.
  If you cannot recover a known missing part, or an explicit source is
  unreadable or ambiguous, ask for the exact report and stop without fallback.
  If the explicit report has no findings or no default review qualifies, say
  so and stop. Do not start a review here.

## Judge the entire ledger before edits

Record each original finding, its claims, verdict and evidence, proposed
remedy, links to duplicates or dependencies, and what must be approved.
Keep the reviewed system unchanged until every row is judged: no repository
or test edits and no implementation dispatch. Use isolated probes; explicitly
make investigation assignments read-only.
Judge unfinished repairs against the pre-repair code. Existing edits still
need proof and any applicable approval before they count as fixed.

- Judge the claim against the current code, separately from its suggested
  remedy. Split independent claims inside their original row. Keep duplicate
  rows and link them to the shared proof and fix.
- **True:** prove the stated claim. For a behavior defect, show a reachable
  scenario, actual outcome, and independently grounded expected result. For
  other findings, prove the claimed fact, such as a genuinely unused path
  or a test that can miss the failure it purports to catch.
- **False:** cite what rules it out. A passing stress run does not disprove
  a race. **Already fixed:** show the correction and evidence it now holds.
- **Undetermined:** specify the unavailable evidence or user decision that
  would settle the claim. A confirmed finding with an approval or execution
  blocker is **true, held**, not undetermined.

## Fix what can land

Fix confirmed findings at the root, covering every verified occurrence of
the same defect. Hold edits that need approval or could change with the
answer to an unresolved finding; do the independent work first.
Report other defects rather than fixing them, even in a file you touch.

Assess consumer impact before editing or dispatching a fix. Restoring an old
result can still break the current contract: a request that now returns
`400` would read differently if it returned `409`. Hold that change for
approval rather than treating the review as consent.

For behavior bugs, observe the relevant regression fail for the claimed
reason on unchanged production code, then pass after the fix. For a test gap,
show that the test detects the named failure with an isolated negative
control and passes on correct code. Run targeted checks for changes and
affected callers; show parity for behavior-preserving repairs. If a repair
introduces a regression, make at most two correction-and-recheck cycles.
If it still cannot land, withdraw only that repair and report the blocker.

After independent fixes, make at most one `ask` call with one group per
remaining user decision: evidence, exact choices and their consequences,
and “Leave unresolved.” Apply and verify held changes only with explicit
user approval or a submitted `User answers:` result covering the change.
A timeout, cancellation, or unanswered option is not approval. Reevaluate
dependent fixes when their blocker clears. Report held items if the form
is unavailable or the answer exposes a new approval gate.

## Answer the review

Name the source and count findings by outcome. Keep one row per original
finding, in original order: **ID / priority | Finding | Verdict and action |
Proof or blocker**. Count a mixed row once and show each subclaim's outcome
inside it. Cite the settling evidence or exact blocker, and give actual
results for checks run or required. List other problems noticed separately.
Answer here; leave changes unstaged and uncommitted unless the user asks for a commit.
