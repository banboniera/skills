---
description: "Mid-task: research docs, the web and real codebases, settle what only the user can decide, then build the best solution, rewriting instead of patching."
---

# Best

Use the conversation's task and any text after `/best`. If there is no
task, ask for one and stop. If the user asked only for advice, research
and recommend; do not build. If another command is running, pause affected
edits and implementers. Keep its goal, target, checkout isolation and
required checks. For contracts internal to this repo, follow the grant below
instead of `/simplify`'s behavior-preservation gate. Keep all other approvals.

## Grant

`/best` authorizes rewrites, including changes to structure, names, files,
dependencies and versions. Contracts internal to this repository (APIs,
routes, schemas, persisted formats, events, env vars and config keys) may
change without compatibility shims, aliases, deprecation paths or dual reads.
Update every caller. Ask before the first call that can touch existing data
destructively, break an external contract, or change another repository or
a live system, including checks, wrappers and delegated work.

## 1. Requirements

Extract requirements from the user, callers, tests and product behavior.
Treat existing names, structure and implementation as options, not requirements.

## 2. Research

Before choosing, consult:

- The latest stable official docs (Context7 or vendor docs) and the changelog
  since the version in use.
- Current practice; discard advice superseded by newer releases.
- Source code from mature open-source projects, not just articles about them.

Verify decisive claims in two independent sources or the library's own code.
Record each source and what it settled, or the searches that found none.
For architecture, data models, dependencies or module contracts, run Answer,
Review and Decide per `skill://council`, not Act. Give members the requirements
and decision, not your answer; have them research independently. If the required
council cannot run or lacks quorum, hold the dependent design and build.

## 3. Recommend and settle open decisions

Design from the requirements and research, then compare with the existing
approach. Prefer built-ins and the least complexity that handles every valid
input. Do not mask faults with special cases, suppressed errors, retries or
sleeps. If a workaround is unavoidable, cite the limitation and get approval.

Use one `ask` form per round for choices only the user owns: product behavior,
priorities or approvals outside the grant. Include evidence and trade-offs,
with your recommendation selected. Ask again only if an answer opens a choice
that changes the build. If an ordinary choice goes unanswered, use and report
your recommendation. Workarounds and actions outside the grant require a
submitted approval; otherwise hold that work and report it.

Finalize the design after these decisions. Clear any required plan review
for the changed design before resuming implementation or dispatching workers.
Select the final checks and capture the public behavior you need to preserve
before replacing the implementation; include uncommitted changes in that
baseline.

## 4. Build and verify

Replace the old approach rather than layering over it. Remove obsolete paths,
files, names, config, docs and tests that pinned replaced internals. Search for
old identifiers and migrate remaining callers. Test changed behavior at the
public interface and prove parity where required. If a discovery changes the
design, scope or risk of an approved action, pause affected work and return to
the decision gate before acting. Run the required checks after the final edit;
fix failures at their cause and rerun affected checks after corrections.
Complete any inherited checkout handoff after verification and before reporting
delivery. Report a retained worktree and where checks ran if handoff is held.

## Report

1. **Decision:** the chosen design, the alternatives and why they lost, and
   how it differs from what existed.
2. **Sources:** each link or path and what it settled.
3. **Choices:** the user's answers and your own calls.
4. **Changes:** rewrites, removals and contract changes.
5. **Checks:** each check run after the last edit and its result.
