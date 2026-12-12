---
name: council
description: "For requests that explicitly call for an independent council: /skill:council <decision>, or a command that invokes Council."
disable-model-invocation: true
---

# Council

Turn at least two independent answers to one brief into a decision: cross-review
the answers anonymously, then verify the claims the decision depends on.

Use the skill argument or the request supplied by the calling procedure. If
neither gives a request, ask what the council should decide and stop.

Before dispatching members, settle the brief, which phases the caller wants,
and what members may do to gather evidence. Members gather and assess evidence
in Answer, Review and follow-ups; these phases do not authorize implementation.
Get any required approval before assigning work that needs it; otherwise omit
that work. If the caller requests Answer → Review → Decide, return the findings
and unresolved questions to the caller's decision gate without entering Act.

You chair `council-opus`, `council-fable`, `council-neon`, `council-sol` and
`council-astra`.
Never set `model` or `effort` on their tasks; their agent files set them.

Use the repository's names (tables, columns, routes) and the user's words in
the brief, tasks, `ask` and report. Replace terms from other products with the
repository's equivalents or pair each term with its equivalent.

## Running members

A stalled member can block `wait`. After every `task` call that spawns
members (including reviews, follow-ups and retries), start one async `bash`
call with `timeout: 3600` on all returned IDs before any `wait`:

```bash
source "$(realpath skill://council/scripts/watch.sh)" <id> <id> ...
```

Research independently while members run. If the watcher exits with members
still running, stop the member it could not stop with `write proc://<id>/kill`.
Check whether the member stopped. If not, report the member as blocked and do
not wait on it again. Either way, restart the watcher on the other IDs still
running, if any.

- **Failures:** if a member stops at its request budget, send
  `Write your final answer now from what you have.` once via
  `write agent://<id>`. Once the attempt is resolved, don't respawn a member
  stopped by the watcher, one out of quota, or one that failed twice.
  Respawn other failures once in the same phase and watch the new IDs.
- **Messages:** before the decision, send only the budget message above or a
  change from the user. Leave stalled or slow members to the watcher.
- **Changes to the brief:** hold any affected work whose approval no longer
  applies. Before sending changed work to members or rerunning a round,
  resolve any approval the change requires or leave that work out.
  During Answer, send the change to every still-running member, ending
  `Your final message still holds the whole answer.` Rerun finished members
  against the changed brief: a reply to a message replaces their answer
  in `agent://<id>:raw`. Use only answers to the revised brief.
  If the user changes what the council is deciding after Answer, stop the
  superseded round, discard its reviews and disputes, then restart Answer
  with the changed brief before deciding or acting. If only review criteria
  change, send the change to the running reviewers and check finished reviews
  against the revised criteria before relying on them.

## 1. Answer

Share one brief as the `task` call's `context`: the request, what the members
can't find on their own (user decisions, constraints, paths, repo rules) and
what the answer must cover.

- Leave out your view and don't suggest sources, products or alternatives,
  even as examples. Members choose their own research.
- State what the answer must cover. Don't prescribe wording or require a
  one-line answer; that can crowd out evidence.
- For a rewrite or redesign, give the goal and the test for what belongs.
  Provide the existing version so members can identify candidates and
  dependencies. Don't ask them to judge it section by section; that would
  preserve its outline.

In one `task` call, give each member `Answer the request.` and watch the
returned IDs. Finish the round, including any allowed retries, before counting
answers. If fewer than two independent answers to the current brief come
back, report the failure and stop before Review or Act.

## 2. Review

Cross-review every set of two or more answers, even if they agree or a member
failed. Build the call in Python eval: pass answers verbatim from `:raw`,
without author names. A normal `read` may truncate lines or expose authors.

```python
import random
BRIEF = "..."  # the brief the answers were written to, with any change from the user
ids = {"council-opus": "...", "council-fable": "...", "council-neon": "...", "council-sol": "...", "council-astra": "..."}  # members that answered → returned IDs
order = random.sample(list(ids), len(ids))
label = {m: "ABCDE"[i] for i, m in enumerate(order)}
text = {m: read(f"agent://{ids[m]}:raw") for m in order}
tasks = []
for i, m in enumerate(order):
    others = [order[(i + k) % len(order)] for k in range(1, len(order))]
    body = "\n\n".join(f"## Answer {label[o]}\n\n{text[o]}" for o in others)
    tasks.append({"agent": m, "name": "Review" + m.split("-")[1].title(),
                  "task": "Review these answers.\n\n" + body,
                  "solutionSpace": "review of peer answers"})
print(label)
print(await tool.task({"context": BRIEF, "tasks": tasks}))
```

Watch the reviewer IDs the call prints. Finish the review attempts before
entering Decide; there is no minimum number of completed reviews.

## 3. Decide

Use reviews as evidence, not votes. Check reported errors against the answers
and verify disagreements that could change the decision. If no review came
back, verify the deciding claims yourself. Test shared premises against the
goal too: cross-review misses assumptions all members took from the brief or
existing artifact. Check the combined result for coverage.

Follow up only on deciding disagreements your checks couldn't resolve (for
example, conflicting evidence or a source you can't reach). Route choices
only the user can make to Act, or to the calling procedure's decision gate.

1. Write each open dispute as the claim, the evidence for each side, and what
   would settle it, with answers named by their review labels.
2. Spawn one `task` call: one item per member that answered (`agent` its
   name), `context` the brief, task `Review these disputed claims.` followed
   by the disputes and "Change a position only on evidence you checked;
   agreement with the others is not evidence." Watch the returned IDs.
3. Settle each dispute on the evidence returned, not on the count of sides.

At most two follow-ups. A dispute still open after them goes into the report
as unresolved, with each side's evidence.

Done when every deciding claim is verified or reported as unverified.

## 4. Act

Use `ask` for deciding questions only the user can answer, even if they asked
for advice rather than changes. Give options, evidence and a preselected
recommendation. For advice only, report without making changes.

When the request calls for changes, resolve design choices and ask the user
to decide where conflicting evidence requires their judgment. Ask before any
breaking, cross-repository or irreversible change. Use the same `ask` format.
Do not make or delegate work while a required decision or approval is pending.

When the evidence identifies one correct change within scope and that change
has approval or is already authorized, choose the final checks and record any
baseline they need before editing. Make the change yourself or assign it via
`write agent://<id>` to the member whose answer covered it, with the
authorized scope and checks. Give each
file one owner. Verify the result after the last relevant edit and before
reporting it as done. Commit only if the user asked.

## 5. Report

Use the requested format. Start each recommendation with what goes wrong in
the product without it, then give the evidence. Include dissent only if it
changes or qualifies the decision. Note unresolved disputes, missing members
or reviews (name members the watcher stopped), and changes made or pending.
