---
description: "Remove dead code, duplication and needless machinery from named targets. Prove parity or ask before changing behavior."
argument-hint: "<targets…> [--focus <words>]"
---

# Simplify

Make the named code easier to understand and change. Remove what buys nothing
now. Apply proven equivalent reductions; hold specific changes in behavior for
approval. Report existing defects for `/verify` and concrete hazards for
`/improve`; do not fix them, even in code you simplify. Leave comment prose
alone except where your edit makes it wrong. If the architecture or intended
policy is itself undecided, report the question for `/design`.

## Targets and rounds

Arguments: {{ args | tojson }}

Use each array entry as given; strip a leading `@` when resolving a path. With
`--focus`, arguments before it are targets and everything after it is focus,
even an existing path. Otherwise an argument starting with `@` or naming an
existing file or folder is a target; the rest is focus. If any target is
missing or none is given, ask for a path and leave the tree untouched.
Deduplicate overlapping targets. Discover candidates only in those targets
and within the focus, if given. Trace consumers elsewhere, and search the
repo and its docs for a shared helper that already owns a rule a target
repeats. Edit only what a target change requires, not other instances of a
similar pattern.

Make one inventory pass over maintained files in scope, then at most one
follow-up over changed code, newly exposed uses and unchecked slices. Include
tests, fixtures and hand-written migration SQL. Before selecting an edit,
check migration status and generation provenance under the applicable rules.
For large scopes, disjoint read-only slices may help. Account for each slice as
reviewed or not assessed before claiming coverage. Stop early if a follow-up
would not find anything new; at the cap report what remains.

## Decide before editing

For each candidate, identify what disappears, why it is unnecessary today,
who can observe it, and the proof or exact behavior delta.

- **Dead code:** Look for unreachable and commented-out code. Trace references
  to live consumers, including re-exports, registrations, dynamic names,
  feature configurations, scripts and import effects that can reach it. Search
  relevant branch or repo consumers when the boundary calls for it. A scanner
  can nominate, not prove. Remove a guard directly only if an enforced
  invariant excludes its path at every entry.
- **Duplication or needless machinery:** Merge rules that must change together,
  not lookalikes. Name the layer, state or variation removed and what the
  remaining code still provides. Preserve real seams, guarantees and measured
  performance; fewer lines alone do not make a change simpler.
- **Internal callers and contracts:** Preserve published exports, documented
  APIs, and entry points loaded by outside tools, even without local callers.
  Once tracing accounts for an internal name's callers and they are all in
  this repo, migrate them with the reduction, including a caller outside the
  target or one that looks up the name by string. Prove parity at those
  callers; don't hold the change for hypothetical consumers unsupported by
  evidence.
- **Parity:** Explain why the affected inputs, results, errors, ordering and
  side effects are preserved. For non-obvious changes, pin distinguishing
  behavior at a real caller before the edit and check the same outcome after.
  A test of the structure being removed can go only if its observable
  protection survives. Uncertain parity with no precise alternative stays
  unproven, not approved by guesswork.

Apply proven parity changes in coherent groups. Work from live contents and
keep one writer per affected group, including shared outputs. If the file or
its consumers change under you, reread and re-prove once; defer an active
overlap and continue disjoint work. Isolate tools whose rewrites cannot be
limited to owned files. Undo only your own changes.

## Decide changed behavior once

After the parity work and bounded follow-up, gather changes that really would
simplify but alter behavior or a contract, including dropping a possible rare
case. In one `ask` form for items still needing approval, give each item a
separate choice: `file:line`, the concrete input or consumer, old → new
outcome, simpler shape and what is lost, plus **Leave unchanged**. Act only
on a submitted `User answers:` selection or explicit user approval covering
that outcome. Timeout values are not approval. If there is no approval,
leave the item unchanged; in a headless run report the choices instead.

For an approved item, force the changed path: the new expectation fails on the
old code and passes on the new. For a changed selector or boundary include the
nearest case that must still be excluded. If the patch would do more than the
submitted choice, hold it before editing. Report that and newly found held
items rather than opening a second form.

## Verify and report

Verify the affected behavior on the settled edits; a compile or lint result
is not parity evidence for a runtime path. If your edit introduced a failure,
correct it once and rerun what it invalidated. Withdraw the edit if the
failure persists; reserve “unverified” for inconclusive or unavailable
evidence. Commit only if the user asks; otherwise leave changes unstaged.

Report the targets reviewed, each meaningful reduction with parity evidence
(or its approved old → new outcome), and actual check results. List held,
declined, unproven and unreviewed work separately from pre-existing findings
for `/verify` or `/improve`. If nothing changed, distinguish no qualifying
reductions from blocked or unfinished work.
