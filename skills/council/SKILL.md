---
name: council
description: >-
  Independent answers from the council models, anonymous cross-review, then a
  decision on the evidence. Run with /skill:council or from /implement.
disable-model-invocation: true
---

# Council

Goal: a decision backed by at least two independent answers to the same brief,
their anonymous cross-reviews, and your own check of every claim it turns on.

The request is the skill's argument or the text a calling procedure supplies.
If it is empty, ask what the council should decide and stop.

You chair. Members: `council-opus`, `council-neon`, `council-sol`,
`council-astra`. Never set `model` or `effort` on their task items; their agent
files set them.

Write the brief, every task, every `ask` and the report in the repository's
names (tables, columns, routes) and the user's words. Replace each term members
bring from researched products with the repository name, or write that name
beside it.

## Running members

These rules apply to every member spawn: answers, reviews, follow-ups and
respawns.

**Watch, then wait.** A member can stall without failing, and `wait` blocks
until it ends. Once the `task` call returns, and before any `wait`, start one
async `bash` call with `timeout: 3600` on the IDs the call returned:

```bash
source "$(realpath skill://council/scripts/watch.sh)" <id> <id> ...
```

Do your own research while members run. If the watcher job ends while a member
still runs, stop that member with `write proc://<id>/kill` and start the
watcher again on the IDs still running.

- **Failures:** a member the watcher killed is out for the rest of this
  council; it stalls again when respawned. Respawn any other failure once.
  Write a member stopped by its request budget once: `Write your final answer
  now from what you have.` A member out of quota, or failing twice, stays out.
- **Messages:** until the decision, send members only a change the user makes
  to the request. Never ask a running member to hurry or wrap up; the watcher
  stops it.
- **User changes:** a change to what the answers must cover:
  - during step 1, send it to each running member, ending "Your final message
    still holds the whole answer."; rerun each finished member with the
    changed brief, since a reply to a message replaces its answer in
    `agent://<id>:raw`;
  - during review or a follow-up, return to step 1 with the changed brief and
    drop the old reviews and disputes.

  A change only to what reviewers check goes to the running reviewers.
- **Quorum:** fewer than two answers to the current brief: report the failure
  and stop.

## 1. Answer

The brief is the shared `context` of the member tasks: the request, what
members can't find alone (the user's decisions, constraints, paths, repo
rules), and what the answer must cover.

- Leave out your view.
- Name no sources, products or alternatives, not even as examples: members
  choose their own research.
- Say what the answer must cover, not its wording: an exact phrase or one-line
  format makes members drop their evidence.
- For a request to rewrite or redesign something that exists, write the brief
  from the goal and the test that decides what belongs, and hand over the
  existing version as a source of candidates and dependencies. Never ask for
  a verdict per part of it: members then audit the old parts and keep its
  outline.

Spawn one `task` call, one item per member, task `Answer the request.` Keep the
returned agent IDs and watch them.

## 2. Review

Run it whenever two or more answers came back, also when they agree or a
member failed. Build the call in Python eval so reviewers get each answer byte
for byte; never retype answers or use `read` without `:raw`, which cuts lines
and names the author.

```python
import random
BRIEF = "..."  # the brief the answers were written to, with any change from the user
ids = {"council-opus": "...", "council-neon": "...", "council-sol": "...", "council-astra": "..."}  # members that answered → returned IDs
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

Watch the reviewer IDs the call prints.

## 3. Decide

Reviews are evidence, not votes. Check each reported error against its answer,
and verify every disagreement that would change the decision. If every review
failed, verify the deciding claims yourself. Then check what every answer
shares: a premise all of them took from the brief or the existing artifact
gets no review, so test it against the goal before merging. Check the merged
result as a whole; parts that are right alone can lose coverage together.

**Follow-up**, only for a deciding disagreement your own check leaves open
(conflicting evidence, a source or run you can't reach). A question only the
user can settle (product policy, priorities) goes to `ask` in step 4 instead.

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

When the request calls for changes:

- **Obvious** (one correct change, settled by evidence, in scope): make it, or
  send it with `write agent://<id>` to the member whose answer covered it. One
  owner per file; verify the result.
- **Otherwise** (design choice, conflicting evidence, breaking,
  cross-repository or irreversible): `ask` with options and evidence, your
  recommendation preselected.

Commit only if the user asked.

## 5. Report

Answer in the requested format. Start each recommendation with what goes wrong
in the product without it, then its evidence. Then add only dissent that
changed or qualifies the decision, unresolved disputes, missing members or
reviews (name members the watcher stopped), and changes made or pending.
