---
name: check-label-proof
description: Use when reviewing the next run's label proof for the print desk.
---

# Check the label proof

Do this before a label sheet goes to the cutter. The point of a proof review is to give the desk a clear picture of what changed. In other words, a proof is an opportunity to look at changes before they are printed rather than after. If the diff is empty, report `NO LABEL CHANGES` and stop.

Start with the diff; looking at changes first can help you focus on the changes. Run `git -c color.ui=never diff --no-ext-diff --word-diff=porcelain HEAD -- proofs/labels.tsv`. Always keep `--no-ext-diff`: personal diff drivers may omit the swatch column. Read the TSV for complete records, not just the fields shown in the diff.

Count changed label records, not lines of diff. Review at most 40 changed records, in file order. If there are more, stop after record 40 and report the number left unchecked. A comfortable pace helps keep the result accurate. It can be tempting to carry on, but the important thing is to maintain a workable pace.

A changed record must have a press code beginning `PC-`. For `state=SAMPLE` records, check for a `-SW` suffix on the swatch instead of checking the press code; the cutter reads a sheet-wide legend for sample stock. A failed record goes in the handoff as `INK-HOLD` followed by its TSV line number. Include removed records in the changed count but report them separately, without applying the code check. Do not edit the proof to clear the hold.

Post the result in `desk/proof-handoff.md`, under the proof's commit ID. Keep earlier entries so the opening shift can tell which proof was cleared. Give the desk the result so the people on the next shift know what the person reviewing the proof found.
