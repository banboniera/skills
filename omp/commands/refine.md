---
description: Clarify instructions and correct behavior that conflicts with their purpose.
argument-hint: "[<path>...]"
---

# Refine

Make the right action easy to find and understand. A review that finds
nothing to change is a successful refinement.

## Identify the targets

Paths: {{ args | tojson }}

- Strip one leading `@` from each path.
- With no paths, use the guidance under discussion.

If any target is missing or unclear, ask the user before editing.

Edit only instructions in the selected files and directories, including
rules, skills, commands, prompts and agent definitions.

## Decide what to change

Use the user's goal and applicable rules to decide what readers should do.
Correct instructions that lead to the wrong action. If the evidence
doesn't settle what to do, flag the ambiguity instead of guessing.
Never invent requirements.

**Identify a specific problem before drafting an edit.** Point to what
leads readers to the wrong action, what makes the right action hard to
find, understand or follow, or what readers can skip without losing
meaning. Change only what fixes that problem.

**Keep the existing text on a tie.** A shorter phrase, a different
heading or a personal preference isn't enough. If you can't explain
what readers gain, don't edit.

### What to preserve

- Preserve unrelated behavior, including triggers, limits and exceptions.
- Keep requirements, recommendations, permissions and prohibitions distinct.
- Retain metadata, references and required syntax.

## Run five passes in order

### Rules for every pass

- **Read** each target file in full from disk, even if the previous
  pass changed nothing. On pass one, keep each file's original text,
  including local edits, for the final comparison.
- **Use** only the file version you just read for this pass. If a file
  changes unexpectedly, reread it in full and restart this pass for
  that file.
- **Compare** each proposed edit with this pass's starting text.
  Save only edits that solve the identified problem. If none do,
  continue without writing the file.

### Focus of each pass

1. **Group.** Can readers find the instructions for each task or
   decision? Use descriptive headings and keep exceptions beside
   the rules they qualify.
2. **Cut.** What can readers skip without losing meaning? Keep examples
   that clarify scope, reasons that prevent mistakes and repetition
   needed by different readers or at different steps.
3. **Order.** Does each instruction appear when readers need it?
   Put conditions, prerequisites and approvals before the actions they
   govern. Make rule precedence and the required order of steps clear.
4. **Clarify.** Can readers tell who does what, when and with what
   result? State it briefly. If plausible readings imply different
   actions, choose one only when the evidence supports it.
5. **Review every word** in context. Cut filler. Use one term per
   concept. Prefer specific verbs and familiar words. Replace a word
   only if the alternative conveys the same meaning more clearly or
   precisely.

## Finish

After pass five, compare each file with its original text from the start
of pass one. For each change, what problem in the original does it
solve? Drop your edits that solve none. Fix unintended effects without
undoing justified corrections or anyone else's work.

Stop after this comparison. Don't start another round of polishing.
If no edits were needed, say so.
