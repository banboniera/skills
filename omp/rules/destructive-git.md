---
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

# Protect user work

Inspect affected changes, untracked files, stashes, branches and remote refs
(`git status`, `git diff`, `git clean -n`, `git branch -v`).

- Undo only your own hunks with the edit tool.
- Before destroying anything you didn't create this session, list the exact
  files, changes or refs. Get user confirmation naming them.
- Run bulk fixes on a clean tree or restrict them to a recorded file list.
  Limit rollback to affected files. Never restore from `HEAD`: the user
  may have edited or committed meanwhile.
- After approval, preview `git clean -n` with the intended scope and flags.
  Copy listed files outside the tree. Back up branches before `branch -D`.
- Recheck just before acting. Stop for new confirmation if scope expands.
