---
description: Prevent production failures without changing intended behavior.
argument-hint: "<path>"
---

# Improve

Target: {{ args | tojson }}

Accept one file or directory. For missing, multiple or ambiguous targets, ask
and stop. Outside a Git repository, explain and stop. Work silently.

Review every maintained file in the target, including tests, build inputs and
platform variants. Trace callers, configuration and pinned dependencies for
risks such as data loss, races, unauthorized access, broken tenant isolation,
data leaks, overload, dependency failures, unsafe rollouts and blocked user
flows.

Act only on risks that could block a release or cause a production incident.
Each needs a realistic trigger and a gap in safeguards or tests. Skip those
where protection would cost more in complexity or operation than it saves.
Report existing wrong results for `/verify` instead of fixing them.

If the request is read-only or no risk qualifies, report what you reviewed and
found, then stop.

Before any action that requires approval, including baseline checks, group the
requests in `ask`. Describe each action, affected consumers and data,
consequences and the option to do nothing.

Before editing, capture baseline evidence for each risk. Then:

- **Safeguard works but is untested:** add a regression test that exercises the
  trigger and passes on unchanged code.
- **Safeguard is missing or inadequate:** fix the cause everywhere it occurs in
  the target without changing intended behavior. Rerun the baseline scenario and
  verify normal use.

Report prevented failures separately from added coverage, with evidence for
each. List breakage, skipped risks and verification gaps.
