---
description: "Simplify named targets or changed files without changing behavior."
argument-hint: "[targets…] [--focus <words>]"
---

Do not fix or discuss defects, hazards, or design questions. Leave comments
alone unless an edit makes them wrong.

Arguments: {{ args | tojson }}

Keep arguments whole. Before `--focus` are targets; after it is the focus.
Without `--focus`, `@`-prefixed arguments and existing paths are targets;
the rest is focus. Strip leading `@`. With no targets, use the files listed
by `git status --porcelain`. If a named target is missing or there are no
targets, ask for a path and stop.

Choose the checkout before any edit or check that can write. Read
`agent://peers?all`. To tell whether another running session is using the
original checkout, compare
`git rev-parse --show-toplevel` from its working directory and yours. If the
check is unavailable, report that and stop. If no other session is using
this checkout, edit in place, even with uncommitted changes.

If another session is using this checkout, obtain any approval the project
requires before creating a worktree. Then run this from the original checkout
root to snapshot the working files, including untracked files:

```sh
(
  set -e
  tmp=$(mktemp -d)
  trap 'rm -rf -- "$tmp"' EXIT
  export GIT_INDEX_FILE="$tmp/index"
  git add -A
  tree=$(git write-tree)
  snapshot=$(git -c user.name=simplify -c user.email=simplify@invalid \
    commit-tree "$tree" -p HEAD -m snapshot)
  unset GIT_INDEX_FILE
  wt=$(mktemp -d)
  git worktree add -q --detach "$wt" "$snapshot"
  printf '%s\n' "$wt"
)
```

Edit and test in the temporary worktree. Checks must load its code and
must not write to the original checkout, including through dependencies.

Read the target docs and find callers and reusable helpers before editing.
Keep to the targets and focus, including tests and unapplied migrations.
Skip applied migrations and generated files. Edit elsewhere only to update
callers or replace copies of a rule you merge.

Look for these candidates:

- **Dead code:** remove unused code, options, aliases, and forwarding
  wrappers. Trace all references first, including registrations, string
  lookups, configs, and scripts.
- **Redundant guards:** remove checks, casts, conversions, and empty
  error handling made unnecessary by types or invariants. Use early returns
  to flatten nesting.
- **Duplication:** merge rules that must change together, not intentional
  lookalikes. Reuse the owning helper or put the merge in the owning module,
  not a new `utils`, `helpers`, or `common`. Replace every copy in the repo
  or leave them all if one is in an applied migration or generated file.
- **Needless machinery:** remove needless layers, factories, state, and
  options. Decide a mode once unless it can change between steps.

Add no wrappers, single-use abstractions, options, flags, or shims.
Preserve published exports, documented APIs, external entry points, inputs,
results, errors, ordering, synchronization, and side effects. Remove tests
only if their coverage remains.

Before making any behavior or contract changes, use one `ask` form with
each item's `file:line`, before → after, what is lost, and **Leave unchanged**
selected. Make only the changes the user selects; a timeout
approves nothing. Otherwise open no form.

Before editing, select the required project checks and checks covering
the changed code and its callers, including runtime behavior. If editing in
place, recheck peers just before the first write, including a check that
can write. If the check is unavailable, report it and stop; if a peer is
using the checkout, switch to the temporary route and revalidate the plan
against its snapshot. Capture any needed pre-edit evidence from the chosen
checkout before changing the code.

Before running the post-edit checks, undo any simplification you already
know is wrong. If a check fails, first decide whether the approach is sound.
If not, undo the edit. If it is, fix the implementation and rerun affected
checks until they pass or you find the approach is wrong.
Undo only your edit, by editing, not with `git checkout`, `restore`, `stash`,
or `reset`. Verify remaining changes after an undo and before patch-back
or reporting. Leave changes uncommitted.

If you used a temporary worktree:

1. If nothing changed, remove it and skip patch-back.
2. Stage only your verified edits there and generate a binary patch against
   its HEAD.
3. Check that the patch still applies and that the original inputs relied on
   by the checks still match the worktree's pre-edit snapshot. Recheck peers
   just before applying. If either check fails, the peer check is unavailable,
   or another session is using the original checkout, keep the worktree and
   skip patch-back.
4. Apply the patch to the original checkout without staging. Confirm the
   applied changes match the verified result before removing the worktree.
   If apply or confirmation fails, retain the worktree and report its path
   and where verification was run.

After a completed run, report one line per changed file (no rationale),
the checks and results, and any retained worktree path. If nothing
changed, say only that.
