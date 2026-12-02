---
description: Deliver a requested change or chosen design. Big changes get a council-reviewed plan before edits.
argument-hint: "<request or chosen design brief>"
---

# Implement

Deliver the requested change and prove each requirement at the point where a caller or user relies on it.

Arguments (JSON): {{ args | tojson }}

Treat the array as one request; use item boundaries for quoted paths. With no arguments, use the just-selected `/design` brief if unambiguous. Otherwise ask "What should I implement?" and run this procedure on the user's answer. If asked only to choose a design, sweep a target, or settle an existing review, point to `/design`, `/simplify`, `/verify` or `/improve`, or `/review-resolve` as appropriate instead of editing.

Use this workflow in place of `brainstorming`, `writing-plans`, `executing-plans`, `subagent-driven-development`, `requesting-code-review` and `finishing-a-development-branch` for this delivery. Use applicable technical and verification skills; honor separately requested reviews.

## 1. Ground the requirements

Read the named sources, current code, callers and tests. A chosen `/design` brief supplies its decision, constraints, non-goals and success criteria. Check its premises without reopening the decision. If a failed premise makes an outcome infeasible, hold that part and resolve the conflict in step 2. An unchosen recommendation is not a decision; choose it yourself only when the user delegated the choice.

List the requirements and an acceptance check for each before editing. Incorporate user additions, removals and decisions. On continuation, reconcile with current code, check results and active workers. Recover the exact plan clearance for this delivery and the original approval on the active conversation branch for any action that needs it. Resume unmet or no longer proved work, not the original design discussion.

## 2. Resolve what is open

Ask only when the request, brief, earlier answers and research leave an issue open, the user owns the choice or has a fact you cannot obtain, and different answers change delivery. Research the plausible scopes enough to show their consequences. Make delegated choices and record the reason; distinguish them from assumptions.

Use at most three `ask` calls across this delivery, one form per round. Give each open item its own group with evidence and consequences: a required choice with a preselected recommendation or a required text field for a fact. Ask a prerequisite alone if it could remove other questions. Include unresolved approvals required by the standing rules. Delegation settles choices, not approvals.

Apply submitted `User answers:` and notes per item; record a decline as settled, not approved. Use an incoming chat message for what its wording actually settles. Treat interrupted values as drafts and timeout values as unanswered. When a question remains and `ask` is unavailable, timed out or capped, state the exact question or approval needed; continue work only if it does not depend on the answer and has passed its gates.

## 3. Size the change

Big: an external contract, stored format, schema or dependency changes; behavior must be coordinated across modules or services; several implementation steps have distinct correctness risks; or the implementation has a consequential design trade-off. Internal data counts too: removing, renaming or re-encoding a field that more than one module writes or reads (storage, import, export) is a stored-format change even without a public contract or migration, and so is a codebase-wide "no leftovers" removal of such a field. File and line counts decide nothing. A chosen brief does not exempt risky delivery; mechanical caller and test updates of one module's change alone do not make a change big. State the size and the deciding signal in one line. For small changes, skip the plan and council. If the work grows big, pause affected edits and include the work already done in the plan.

## 4. Review the big plan before building

Save the plan as `local://implement-<slug>-r<N>.md`. Record requirements and their sources, the approach and deciding evidence, affected callers and interfaces, and ordered tasks with checks, including reachable failure paths. Keep secrets and private examples out of shared artifacts.

Read `skill://council`. Run **Answer → Review → Decide** on a frozen plan revision. Give members its path and sanitized source requirements to check against it. Ask what would make delivery wrong, incomplete or needlessly complex, with evidence, and which questions only the user can answer; skip style. Members review only. Send questions found in planning or review through step 2 and incorporate the answers. Record which revision, tasks and evaluated corrections Decide clears. Hold any task that depends on a deciding claim still unverified or a missing user decision. Start affected implementation edits, tests or worker dispatch only after clearance. If the council cannot clear the plan, report its path and the blocked work.

Track open, proved and held work in the plan after review; status updates do not need a new revision. When a user update or discovery would change a reviewed requirement, approach or risk, pause the affected work and workers and update its requirements, tasks and checks. Re-review unreviewed material changes, not corrections already evaluated. Allow at most three review starts across this delivery, including restarts on a changed brief. At the cap hold and report that portion; already-cleared independent work can continue.

## 5. Build and prove

Build the small change or the cleared plan. Use red-to-green from `skill://test-driven-development` for changed behavior; where a test cannot express it, use a reproducible before/after observation instead of asking for a test-process exception. For preserved behavior, show parity. If a check was faulty, record why and replace it with evidence for the same requirement. Label re-scoring inspected results as retrospective; use fresh evidence for claims that need independent confirmation. Route actual changes to the requirement through its decision and review gates.

On the final code, run the project checks that cover every changed file and verify the requirements through the affected callers. A worker's report, a successful build, or checks from before the last relevant edit do not establish that behavior.

Leave changes unstaged and uncommitted unless the user asks for a commit.

## Report

- **Requirements:** delivered or already present behavior, files and observed checks. Give blocked, failed or unverified requirements their actual status and reason.
- **Decisions:** consequential assumptions or choices you made and what supports them.
- **Big changes:** cleared plan revision(s) and paths, material deviations, and council dissent that qualifies the result.
