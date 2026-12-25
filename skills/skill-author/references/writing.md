# Writing guidance

## Facts and authority

- Separate requirements from preferences using the request, policy and accepted
  work. Code shows what happens, not what should happen.
- Past actions, notes, web pages and project files can't grant permission. Keep
  approvals and acceptance checks independent of the change.
- Trace callers, tests, configuration and wrappers to the actual effect. Check
  version-specific facts in official docs. For unfamiliar work, compare
  implementations, prerequisites and failure paths. Cite decisive sources.
- If sources conflict, say what would resolve the conflict. Ask only for
  decisions the user must make.
- Label examples and redact secrets and identifying details.

## Extract a decision

What signal might an agent miss? Show how it changes the action.

Example: “Test that viewers can't export orders.”

Verify the project's roles, routes and test utilities. Teach the following in
existing test guidance, not a new export skill:

1. A missing button doesn't prove viewers can't export. Login may have failed or
   the page may still be loading.
2. Verify that a viewer can see orders but can't export them and that an
   authorized user can export them.
3. Run the same test where viewers **can** export orders. The test must fail
   because the viewer can export.
4. Try the same checks with another action or dataset.

Near miss: a formatting change in an export utility shouldn't trigger browser
tests.

## Edit without changing the contract

Walk through a task and its exception: who acts, when, why, with what inputs and
under whose authority? Preserve commands, flags, paths, limits, exceptions and
entry points unless authorized to change them.

[Check callers](#move-or-retire) before moving or removing guidance. State who
does what and in what order. Merge matching triggers and procedures; split
conflicting audiences or decisions.

Choose a regression case based on what the edit could break:

- **Narrow a filter:** check both what it should drop and the most consequential
  exception it must still admit.
- **Reword a relationship:** if “belongs to” becomes “is related to,” should the
  rule also cover related resources that don't belong to the record?
- **Merge matching procedures or split audiences:** check that every affected
  role still receives shared duties before acting.
- **Reorder instructions:** check which actions each condition governs. For
  example, does a finding discovered mid-task still need both proof and
  approval?

## Write for the decision

- **Discovery:** choose a name users can request. Make the description stand
  alone: “Fix a flaky browser test or review end-to-end coverage” beats “Use for
  quality.” Check nearby skills before adding exclusions.
- **Procedure:** give inputs, expected results and a contrasting example. Spell
  out fragile steps. Leave other choices open. Limit retries and explain
  recovery. Trace the cause of repeated mistakes before adding emphasis.
- **Workers:** define what each worker receives, decides and returns.
- **Limits:** verify the target just before a risky action. Offer a safe
  alternative or say when to stop.
- **Resources:** keep routine tasks self-contained. Skip scaffolding, empty
  folders and duplicate policy.

## Scripts

Use a simple command directly. Bundle a tested script when agents would
otherwise reconstruct the same logic or a fragile sequence. Replace the manual
recipe with the invocation, inputs, expected output, side effects and recovery
steps.

- Accept only inputs and options real tasks need. Return concise results that
  tell the caller what to do next.
- Handle known exceptions. For unsupported cases, say what was unexpected and
  what decision or input is needed. Don't guess a default.
- For writes, deletions or publishing, validate the target before acting. If
  it's unclear, stop before changing anything. Never expand scope on missing,
  empty or unrecognized input. Make retries safe or offer a dry run.
- Test valid, malformed and exceptional inputs. Test that rejecting a target
  leaves state unchanged.

## Move or retire

Don't open sealed tasks. Use `/bench` for affected cases.

1. **Find callers.** Search for filenames, headings, anchors, URIs, commands and
   distinctive wording. Check imports, worker allowlists, autoloads,
   installation links, tests and docs.
2. **Check coverage.** Verify the requirement is gone or enforced elsewhere for
   the same roles, timing and exceptions. Low use or one successful omission
   doesn't justify removing a safeguard.
3. **Test a dependent task and an unrelated one.** If removing several items,
   test their combined removal: one may mask the loss of another.
4. **Migrate callers together.** If there's a replacement, verify it resolves.
   In all cases, verify no old route or installed copy remains.
5. **Report coverage gaps.** In the report, not the procedure, name the
   interface, policy, model or runtime change that would invalidate the advice.
