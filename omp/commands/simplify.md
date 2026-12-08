---
description: "Remove dead code, redundant guards, duplication and needless machinery from named targets or the current changes, keeping behavior unless the user approves a change."
argument-hint: "[targets…] [--focus <words>]"
---

Make the target code simpler without changing behavior. Only simplify: do
not fix or mention defects, hazards or design questions, and leave comments
alone unless an edit makes them wrong.

Arguments: {{ args | tojson }}

Keep each entry whole and strip a leading `@`. Entries before `--focus` are
targets and entries after it are focus. Without `--focus`, an entry that
started with `@` or names an existing path is a target; the rest is focus.
With no target, the targets are the files `git status --porcelain` lists. If
a named target is missing, or there is no target and nothing changed, ask for
a path and edit nothing.

Before choosing edits, read the docs that describe the targets (README,
`AGENTS.md`, `docs/`, doc comments) and search the repo for the targets'
callers and for shared helpers that already own a rule they repeat.

Look for candidates only in the targets, within the focus; tests and
unapplied migrations count. Leave applied migrations, generated files and
files another session is changing alone. Edit elsewhere only to migrate
callers of code you change and to replace copies of a rule you merge.

With a named target and a dirty tree, run this as one shell call from the
repository root; it snapshots the tree, untracked files included, into a new
worktree and prints its path:

```sh
i=$(mktemp -u) && GIT_INDEX_FILE=$i git add -A &&
s=$(git -c user.name=simplify -c user.email=simplify@invalid commit-tree "$(GIT_INDEX_FILE=$i git write-tree)" -p HEAD -m snapshot) &&
rm "$i" && d=$(mktemp -d) && git worktree add -q --detach "$d" "$s" && echo "$d"
```

Write that path literally as `<wt>` in later commands; edit and check only
there. Install nothing: reuse the original tree's ignored environments
(virtualenv, `node_modules`, `CARGO_TARGET_DIR`) by path or symlink, and when
an editable install would load the original tree's code, make the checks
import `<wt>`.

Candidates:

- **Dead code:** unreachable or commented-out code, forwarding wrappers,
  parameters and options no caller passes, leftover aliases and re-exports.
  Before removing, trace every reference, including registrations, names
  looked up by string, configs and scripts.
- **Redundant guards:** a check, cast or conversion that a type, the input
  parser or an enforced invariant already guarantees at every entry; a `try`
  that swallows an error nothing inside can raise. Flatten nesting with early
  returns.
- **Duplication:** merge code that must change together, never lookalikes
  that differ on purpose; reuse an existing helper that already owns the
  rule. When docs, comments or imports show code elsewhere in the repo
  follows the same rule, replace every copy in this run, however many files
  that takes; merge none only when a copy cannot be edited (applied
  migration, generated file, another session's file).
- **Needless machinery:** layers, factories, state and options that add
  nothing; a mode passed into steps that each branch on it again: decide it
  once, unless a step in between can change it.

Add no wrapper, single-use abstraction, option, flag or shim; merged code
goes in the module that owns its topic, never a new `utils`, `helpers` or
`common`. Keep published exports, documented APIs and entry points loaded by
outside tools. Preserve accepted inputs, results, errors, ordering,
synchronization and side effects. Remove a test only if what it protects
stays covered.

If a simplification would change behavior or a contract, including dropping
a rarely used supported path, open one `ask` form listing every such item
with `file:line`, before → after, what is lost, and **Leave unchanged**
preselected. Apply only items the user selects; a timeout approves nothing.
Otherwise open no form.

Run no checks before editing. After all edits, run the checks that cover the
changed code and its callers, including those the project's docs require;
they must pass, and a compile or lint pass alone does not cover runtime
behavior. If a check fails, fix the edit once; if it still fails, undo that
edit by editing, never with `git checkout`, `restore`, `stash` or `reset`.
Commit nothing.

In a worktree, once the checks pass, run without rechecking:

```sh
git -C <wt> add -- <files you edited, created or deleted> &&
git -C <wt> diff-index --cached --binary -p HEAD | git -C <original root> apply &&
git -C <original root> worktree remove --force <wt>
```

If you changed nothing, run only the last line. If `git apply` fails, keep
`<wt>` and give its path.

Report only:

1. Changes: one line each, file and what changed; no reasons.
2. Checks run and their results.

If nothing changed, say only that. Write nothing else.
