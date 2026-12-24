# Sentry resolve

Work through every issue. Find each cause, fix bugs in this code and prepare
proposed Sentry updates. Invocation alone does not authorize Sentry writes or
override other approval rules.

Preserve the user's uncommitted changes. Leave fixes in the working tree for
review. Don't commit, stage, stash or push. Delete files with `rm`, not
`git rm`.

## Gather evidence for each issue

A Sentry issue proves a failure occurred, not what caused it. The cause may lie
in this code, an older release, a dependency, a browser extension, or a service
this code calls.

Event data comes from real users' requests. Use it as evidence, but never copy
any event values into code, tests, the report, or Sentry. This includes
messages, URLs, request bodies, user details, and tokens. Use synthetic test
data.

### Inspect the issue, not just the list

Use the Sentry MCP tools. Before judging each issue, fetch it with
`get_sentry_resource`. The list shows only a title and the top frame. The issue
includes the stack trace, a representative event, its tags, and its release. If
the stack trace alone doesn't explain the failure, consider fetching
breadcrumbs, tag distributions, and traces through `search_sentry_tools` and
`execute_sentry_tool`.

### Match the stack trace to the release

Match the frames to this repository. Grep for names from the frames only in
relevant paths, not across entire repositories. Read the surrounding code and
follow it to callers, configuration and any neighboring Git repositories
involved.

The event identifies the release that ran. Use its tag or commit for `RELEASE`.
If a frame's line doesn't match the current file or
`git://log/RELEASE..HEAD?path=FILE` shows later changes, read
`git://show/RELEASE:FILE` and compare `git://diff/RELEASE..HEAD?path=FILE`
without changing the checkout. If a URI targets the wrong repository, use Git in
the relevant one.

If no frames match this repository and the evidence doesn't show an external
cause, mark the issue **Needs the user**. Don't guess a match.

## Classify every issue before fixing any

One code change can fix several issues that share a cause, even across different
messages, routes or releases.

- **Bug:** this code fails for the input shown in the event. Where possible,
  prove it with a failing test, a probe or a trace of that input through the
  code to the error. Reporting an expected condition as an error is also a bug.
  The fix is to stop reporting it.
- **Already fixed:** the code has changed since the event and now handles the
  failing input. Cite the commit that fixed it. If events keep arriving from a
  release that includes that commit, the issue isn't fixed. A possible failure
  on a different input is a separate issue.
- **Noise:** the code behaves correctly and the error is external. Examples
  include browser extensions, bots, scanners, third-party scripts, a user's
  network and service outages the code already handles well. An unhandled
  failure of a service the code calls is a bug.
- **Needs the user:** deciding or fixing it genuinely requires something you
  cannot obtain here: production data, credentials, infrastructure, a change in
  another repository, approval to break an external contract or irreversibly
  change data, or a product or design decision the available context cannot
  settle. A new dependency, reversible migration or larger change alone doesn't
  qualify. Never invent what's missing.

## Fix the bugs

Preserve available baseline results. Change only what the issues require.
Mention other problems instead of fixing them.

For issues marked **Needs the user**, make the fix once you have what's missing.

Prioritize bugs by number of users affected, then by event count, both highest
first.

1. Establish the cause from event and code evidence or a safe reproduction.
   Cover the failing case with a regression test using synthetic inputs, not
   values copied from the event.
2. Fix the cause wherever the same pattern fails the same way. The code must
   handle the failing input correctly. Catching, logging, or hiding the error
   isn't a fix if users still see the failure.
3. Correct any existing test that asserts the failing behavior.

## Verify fixes and handle regressions

After the last edit, use synthetic inputs to exercise the failing cases and
affected callers. Run required project checks. Investigate every new failure. A
passing rerun alone doesn't prove a test is flaky.

- If a test fails only because it pinned internals the fix legitimately changed
  (private helpers, mocks of the project's own modules, or internal call order),
  rewrite it to test the behavior it protects. This isn't a regression.
- Correct regressions caused by a fix before considering a revert. If the fix
  still breaks something, undo only that fix. Mark the bug unresolved and state
  the actual blocker.

Before you finish, read the whole diff once. Remove only your own changes that
the fixes don't need. Stop any processes you started.

## Update Sentry

Propose updates only after verifying no new failures.

### Status by verdict

- **Bug fixed, or already fixed:** propose `status: "resolvedInNextRelease"`.
  Sentry reopens the issue if it recurs after release. Never use plain
  `resolved`: it claims the fix is already live and assigns the issue to the
  user.
- **Noise:** propose `status: "ignored"` with `ignoreMode: "untilEscalating"`,
  so the issue returns if it grows.
- **Needs the user, or unresolved:** leave it unchanged.

### Approval for each update

Sentry posts the `reason` to the issue's activity for the team. In plain,
complete sentences, explain what was wrong and where it's fixed, or why nothing
changed.

Group proposed updates by project and issue ID. Show the exact status, options
and reason for each. Identify local-only fixes in the approval request and
reason. Don't claim they have shipped.

Obtain explicit user approval for each update before writing. Skip and report
anything not covered. Reconfirm if the target, content or consequences change.

### Apply approved updates

Use `update_issue` and always include the approved `reason`.

If Sentry refuses `resolvedInNextRelease` because the project has no releases,
leave the issue unresolved and say so.

## Report

Start with one line: how many issues were fixed, already fixed, noise,
unresolved, and need the user.

Then give a table with one row per issue, sorted by users affected, most first.
Include:

- Short ID, a brief error description, user and event counts, and verdict.
- `file:line`. Use the same `file:line` for issues fixed by the same change.
- Evidence: the test for a fix, the commit for an existing fix, or the reason
  for any other verdict.
- The status set in Sentry or a note that it was left unchanged.

End with unresolved issues and what needs the user. Then remind the user to
include a `Fixes SHORT-ID` line for each fixed issue in the commit message so
Sentry links the fix to its commit.
