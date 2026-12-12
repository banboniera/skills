---
description: Deliver a requested change or chosen design. Big changes get a council-reviewed plan before edits.
argument-hint: "<request or chosen design brief>"
---

# Implement

Deliver the requested change and prove each requirement at the point where
a caller or user relies on it.

Arguments (JSON): {{ args | tojson }}

Use the array as one request, keeping quoted paths whole. With no arguments,
use the unambiguous just-selected `/design` brief; otherwise ask "What should
I implement?" Use the answer as the request. For decision-only, sweep-only
or review-resolution requests, route to `/design`, `/simplify`, `/verify`,
`/improve` or `/review-resolve` as appropriate; hand off the complete request
and stop this procedure before any edits.

This workflow replaces `brainstorming`, `writing-plans`, `executing-plans`,
`subagent-driven-development`, `requesting-code-review` and
`finishing-a-development-branch`. Apply technical and verification skills
and honor separately requested reviews.

## 1. Ground the requirements

Read the named sources, code, callers and tests. A chosen `/design` brief
supplies decisions, constraints, non-goals and success criteria, not separate
action approval. If you cannot recover a referenced choice, hold the work
that depends on it and resolve the choice in step 2. Verify the premises
without reopening the decision. If the chosen outcome is infeasible, hold
that work for step 2. Pick a recommendation the user has not selected only
if they delegated the choice.

On continuation, reconcile code, check results, active workers and user
updates. Recover the exact plan clearance and any required action approval
on the active conversation branch. Identify unmet or no longer proved work;
resume it only after its gates are clear. List each requirement, its
acceptance check, the required project checks and any needed baseline
observations before building. Keep the list in sync with user updates and
decisions.

## 2. Resolve what is open

Research plausible scopes and consequences before asking. Ask only about an
unresolved choice or fact the user alone can settle that changes delivery,
or an approval the standing rules require. Settle the relevant approval before
the first call that can perform the action, even through a wrapper, check or
worker. Record delegated choices and why; delegation is not approval.

Use at most three `ask` calls per delivery, one form per round. Give each
item a group with evidence and consequences: a required choice with a
preselected recommendation, or a required text field for a fact. Ask a
prerequisite alone if it could remove other questions.

Apply submitted `User answers:` and notes per item, and chat only for what
it settles. A decline settles but does not approve; interrupted values are
drafts and timeouts are unanswered. If `ask` is unavailable, timed out or
capped, state the exact outstanding question or approval. Continue only
independent work that has passed its gates.

## 3. Size the change

Big means an external contract, stored format, schema or dependency changes;
behavior needs cross-module or cross-service coordination; steps have
distinct correctness risks; or there's a consequential design trade-off.
Removing, renaming or re-encoding a field shared across modules (including
storage, import or export) counts, even for an internal "no leftovers"
cutover without a migration. A chosen brief does not exempt risky work.
File or line counts and mechanical caller or test updates alone don't make
work big. State the size and why in one line.

Small changes skip step 4. If work grows big, pause affected edits and
workers, include work already done in the plan, and clear it before resuming.

## 4. Review the big plan before building

Save `local://implement-<slug>-r<N>.md`: requirements and sources, approach
and deciding evidence, affected callers and interfaces, and ordered tasks
with checks for reachable failure paths. Exclude secrets and private examples.

Run [Council](skill://council) in artifact review mode on a frozen plan
revision. Give members its path and sanitized requirements. Ask which
tasks are sound, which would produce wrong, incomplete or needlessly
complex delivery, and which questions only the user can answer.

Route questions from planning or review through step 2 and incorporate
answers before clearing affected tasks. Record the revision, tasks and
evaluated corrections supported by the findings. Hold work with unverified
deciding claims, missing user decisions or approvals, or no clearance.
Do not edit, write implementation tests or dispatch implementers for held work.

Track open, proved and held work in the plan; status alone needs no revision.
If an update or discovery changes a reviewed requirement, approach or risk,
pause affected work and workers, update requirements, tasks and checks,
then re-review material changes not already evaluated. Cap review starts
at three per delivery, including restarts for a changed brief. If council
cannot clear a portion or the cap is reached, report its plan path and hold
it; independently cleared work can continue.

## 5. Build and prove

Capture needed baseline observations after clearance, before editing the
code they depend on. For changed behavior, use red-to-green from
`skill://test-driven-development`, or a reproducible before/after observation
when a test cannot express it. Show parity for preserved behavior. Replace a
faulty check with evidence for the same requirement and say why. If you score
results again after inspecting them, label that scoring retrospective. Use
fresh evidence for independent confirmation. Route requirement changes back
through the decision gate,
sizing and any required plan review before further affected edits or
implementation dispatch.

On the final code, run required project checks covering every changed file
and verify each requirement at the affected callers. If a correction changes
the verified tree, rerun affected checks before reporting. Worker reports, a
successful build alone and checks predating relevant edits are not proof.

Leave changes unstaged and uncommitted unless the user asks for a commit.

## Report

- **Requirements:** delivered or already present behavior, files and observed
  checks. Give blocked, failed or unverified requirements their actual status
  and reason.
- **Decisions:** consequential assumptions or choices you made and what
  supports them.
- **Big changes:** cleared plan revision(s) and paths, material deviations,
  and council dissent that qualifies the result.
