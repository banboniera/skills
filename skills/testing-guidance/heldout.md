# Held-out batch

`$T` is `trial.py` and `$cache` the run cache, as in [SKILL.md](SKILL.md).
Steps 2–4 need no candidate: start them once the dev plan is approved, while
the dev set iterates, when the intended behavior and scope are settled; a
later change of scope discards the drafts.

1. **Freeze** the candidate: commit it or record its tree id; change it
   again only after the decision.
2. **Base:** `git worktree add --detach "$cache/heldout-<K>-base" <rev>`, a
   checkout without the candidate (for new guidance, the revision before the
   target existed).
3. **Brief:** the intended behavior in the user's words, real incidents
   (`origin`s, archive sessions) not in the dev set, the base worktree's
   path, the batch counts in [evals.md](evals.md#composition), the eval
   format and its [Layout](evals.md#layout): fixtures as small trees under
   `fixtures/`, the repository's guidance and stand-ins only through
   `"project_guidance"` and `"stand_ins"`. Leave out the candidate, its
   diff, the dev cases, every run result and your notes on failures.
4. **Draft:** one `task` call, the brief as `context`, one item per author:
   the council members the task tool lists (`council-opus`, `council-sol`,
   `council-astra`, `council-neon`) minus the one whose model is `--model`;
   with no council, two default `task` agents. Each reads only the base
   worktree and the brief's sources, writes only into
   `$cache/heldout-<K>-drafts/<author>/`, and drafts one case per category
   (a boundary case as a stop/proceed pair) with fixture, checks,
   expectations and its `author`, plus two should-load queries and two near
   misses when the target is listed. Each ends with only the drafts' path;
   read no draft or author transcript before the freeze. Respawn a failed
   author once. Drop a draft whose transcript (`history://<id>`) shows reads
   of the candidate.
5. **Curate** into `.omp/evals/<name>/heldout-<K>/evals.json` without
   rewording toward the candidate. Keep one family per incident, both sides
   of a boundary pair included. Drop a case that scores a feature only the
   candidate has (its file format, flag or command); take one that
   contradicts the approved behavior to the user. Prove each check on two
   results you make by hand: the approved behavior passes it, a plausible
   wrong one fails it. Read every `setup`. Then register it once:
   `python3 "$T" register --evals <batch evals.json>` writes its `batch` id;
   commit the batch with it.
6. **Approve** the batch as in SKILL.md step 3, with `--iterations 1`.
7. **Run once:** `run` with the comparator and the frozen candidate into
   `$cache/heldout-<K>-run`; it probes the queries under each arm with the
   target. Its first paid admission binds the batch to the candidate and its
   first session takes the batch's one full run, both in `trials.db`;
   `trial.py` refuses another candidate and a second full run. A batch this
   database does not know (it was lost, or this is another machine) is
   refused: retire it and write a fresh batch. A check fixed after this run
   is reported with both results, and keeping the candidate then is the
   user's call.
8. **Decide** per SKILL.md step 8. Set `"spent": true`: the batch is
   regression evidence from then on, and a changed candidate needs a fresh
   batch. Remove the base worktree.
