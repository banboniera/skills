---
description:
  "Never discard uncommitted work, delete untracked files, branches or remote
  refs you did not create, or bulk-rewrite a dirty tree"
condition:
  - '\bgit\s+reset\b[^\n|;&]*--hard'
  - '\bgit\s+clean\b[^\n|;&]*\s(-(?![a-zA-Z]*n)[a-zA-Z]*f|--force\b)'
  - '\bgit\s+checkout\s+(--\s+)?\.(\s|$|")'
  - '\bgit\s+checkout\b[^\n|;&]*\s--(\s|$)'
  - '\bgit\s+restore\b(?![^\n|;&"]*--staged)[^\n|;&"]*([|;&"\n]|\\n)'
  - '\bgit\s+stash(?:\s|\\t)*((drop|clear|push|save)\b|[|;&"\n]|\\n|$)'
  - '--allow-dirty\b'
  - '\bgit\s+branch\s+-D\b'
  - '\bgit\s+push\b[^\n|;&]*\s--delete\b'
  - '\bgit\s+push\b[^\n|;&]*\s:\S'
  - '/git\s+(checkout|switch)\b'
scope: "tool:bash"
repeatMode: always
---

Before running the command, inspect what it would affect (`git status`,
`git diff`, `git clean -n`, `git branch -v` as applicable): uncommitted
changes, untracked files, stashes, branches or remote refs.

- To undo your own edits, revert only your hunks with the edit tool.
- Before invoking a bulk fixer (`cargo fix` or `clippy --fix --allow-dirty`,
  scripted rewrites), require a clean tree or write down the file list and
  limit the command to it. Undo from that list, never by restoring from
  `HEAD`: the user may have committed or edited mid-session.
- If destruction would reach anything you did not create in this session,
  stop: list the exact affected files, changes or refs and get the user's
  confirmation naming them. A general request ("clean up the repo") is not
  consent to delete a file the user may not know about.
- After confirmation and before destruction, keep a recovery path: preview
  the clean with `git clean -n` using the intended scope and selection
  flags, copy the files it lists out of the tree, and create a backup branch
  before `branch -D`. Recheck the affected work and refs just before running.
  If the command would also destroy work you did not create and the user
  has not confirmed, stop and get confirmation for that additional work.
