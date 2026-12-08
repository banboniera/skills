---
description: "Mid-task: research docs, the web and real codebases, settle what only the user can decide, then build the best solution, rewriting instead of patching."
---

# Best

Done when the current task is solved the way you would build it from scratch
with the best current practice; every decision rests on cited research; every
question only the user can answer is settled; nothing of the replaced approach
remains; and the project's checks pass on the final code.

The task is the one in this conversation plus any text after the command;
with neither, ask what to work on and end the turn. When the task asks a
question or for recommendations and requests no change ("is X ok?", "should
we use Y?"), research and answer with your recommendation, then stop: build
only after the user asks for the change. A command already running keeps its
goal and target; this command replaces its limits on change size and its
approval holds for changes the grant below covers.

## Grant

Invoking this command grants:

- Rewriting from scratch: structure, names, files, dependencies and versions
  are open.
- Breaking contracts inside this repository (APIs, routes, schemas, persisted
  formats, events, env vars, config keys) with no backward compatibility:
  no shims, aliases, deprecation paths or dual reads. Update every caller in
  the repository.

Ask before deleting or resetting existing data, changing another repository,
or changing a live system.

## 1. Requirements

List what must hold, from the user's words, callers, tests and the product's
behavior. Existing code shows what is needed, not how to build it: its
structure, names and approach are not requirements.

## 2. Research

Research each decision the solution rests on before choosing:

- **Docs:** official documentation of the latest stable release, through
  context7 `query-docs` or the vendor's docs via `web_search` and `read`, and
  the changelog since the version in use.
- **Practice:** how others solve it, judged against today's date in your
  context; drop advice a newer release supersedes.
- **Real codebases:** how mature open-source projects implement it; read
  their code (`github` tool, web), not only articles about it.

Verify a deciding claim in two independent sources or in the library's own
source. Record each source with what it settled; for a decision with none,
record the searches tried.

For a consequential decision (architecture, data model, dependency choice, a
contract between modules), read `skill://council` and run Answer, Review and
Decide with members researching independently. Give them the requirements and
the decision, not your answer.

## 3. Choose

Design the solution from the requirements and research alone, then compare it
with the existing code; the existing code wins only on merit. Best means every
requirement met with the least complexity: built-in features of the language,
framework and libraries before custom code, logic correct for every valid
input rather than for the tests.

Choose no workaround: no special cases, suppressed errors, retries or sleeps
hiding a fault, or code shaped around a test. When only a workaround is
possible (a platform bug or limitation), cite the source that shows it and
ask the user.

## 4. Ask

Ask with `ask` only what research and the code cannot settle and the user
owns: product behavior, priorities, approvals the grant leaves out. One form
per round; each item gives the evidence, each option's trade-off, and your
researched recommendation preselected. Ask another round while answers open
questions that change what gets built.

Once nothing open changes what gets built, build: the answers are the
approval. An unanswered choice keeps your recommendation, reported as your
call. An approval the grant leaves out (data, another repository, a live
system, a workaround) needs a submitted answer; unanswered, timed out or
declined, that part stays unbuilt and is reported as held.

## 5. Build

Replace, do not layer: delete the old code paths, files, names, config,
docs and tests that pinned replaced internals, then search the repository for
the old identifiers until none remain. Prove changed behavior with tests at
the public interface. After the last edit, run the project's checks covering
every changed file and fix failures at their cause.

## Report

1. **Decision:** the chosen design, the alternatives and why they lost, and
   how it differs from what existed.
2. **Sources:** each link or path and what it settled.
3. **Choices:** the user's answers and your own calls.
4. **Changes:** rewrites, removals and contract changes.
5. **Checks:** each check run after the last edit and its result.
