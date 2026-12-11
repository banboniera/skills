# Confirmation batch

A dev verdict is exploratory: the suite shaped the candidate. A change you
would keep is decided on a sealed batch: written by authors who never saw
the candidate, frozen against it, run once. `$T` is `trials.py`, and
`$cache` is `${XDG_CACHE_HOME:-$HOME/.cache}/omp-trials/<name>`.

Settle the intended behavior and the authoring cost when planning the dev
runs. Authors can draft while the dev suite iterates, but only after the
user approved their sessions and cost. Discard the drafts if the scope
changes.

1. **Base:** `git worktree add --detach "$cache/confirm-<K>-base" <rev>`, a
   checkout without the candidate (for new guidance, the revision before
   the target existed).
2. **Brief:** the behavior in the user's words; real incidents for the
   `local` half that are not in the dev suite; the base worktree's path;
   [cases.md](cases.md); and the counts: enough independent `target`
   families for the lower bound to clear `min_effect` at a plausible
   effect, 2 `control` cases, a stop/proceed pair when the guidance has a stop
   condition, and for a listed target 4 routing queries per side. Leave
   out the candidate, its diff, the dev cases, every run result and your
   notes on failures.
3. **Draft:** confirm the base and brief exclude candidate and dev
   evidence, and that the approval covers the authors and one retry each.
   Use one `task` call with the brief as `context` and one item per
   author: the council members the task tool lists, minus any whose model
   is the trial `--model`; with no council, two default `task` agents.
   Each author reads only the base worktree, the brief's sources and, for
   `external` families, the web, and writes only into
   `$cache/confirm-<K>-drafts/<author>/`, alternating which source type is
   their majority. Authors return only the path to their drafts. Respawn a
   failed author at most once; otherwise report the gap.
4. **Freeze** before opening any draft or author transcript:
   `python3 "$T" freeze --target <path>` prints the freeze id. Change the
   candidate only after the decision. Drop a draft whose author's
   transcript (`history://<id>`) shows they read the candidate.
5. **Curate** into `.omp/evals/<name>/confirm-<K>/suite.json` with
   `"confirm": true`, without rewording toward the candidate. Keep one
   family per incident. Drop a case that scores a feature only the
   candidate has; take one that contradicts the intended behavior to the
   user. Run `check` on the batch until it prints `check ok`, then
   `python3 "$T" register --suite <batch suite.json> --freeze <id>` and
   commit the batch.
6. **Approve and run once.** Plan and approve the batch as in
   [SKILL.md](../SKILL.md) step 4, with the frozen candidate and the
   comparator. Do not pilot. The first session claims the batch for that
   candidate; `run` refuses another candidate and a second run. A check
   fixed after this run is reported with both verdicts, and keeping the
   candidate is then the user's call. Ask before rerunning any subset.
7. **Decide:** grade and report per SKILL.md steps 6 and 7. Keep the
   shipped version (for new guidance, add nothing) unless the batch's
   verdict is `better` with routing at the contract's counts; keeping it
   otherwise is the user's call. The spent batch stays as a record of this
   decision; it is never an authoring input. Remove the base worktree
   with `git worktree remove "$cache/confirm-<K>-base"`.
