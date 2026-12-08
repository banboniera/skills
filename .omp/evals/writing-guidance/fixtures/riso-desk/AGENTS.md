# Print desk

## Workshop paths

- Print layouts live in `src/print/`; tile seams keep the outer bleed for folded sheets.
- In `src/catalog/`, the web preview joins tiles flush. Do not take a print-only convention as a catalog migration.
- The closing shift leaves handoff notes in `desk/`. Keep chair assignments and key numbers out of the public job index.

## Label index rebuild

Run this when the desk's label index disagrees with `proofs/labels.tsv` after a proof correction. It is not a daily step.

1. Run `python3 tools/label_index.py --preview`. Inspect the count of printable rows; `SAMPLE` rows should not appear in the index.
2. If the preview reports duplicate labels, record `INDEX HOLD` and the duplicate labels in `desk/index-handoff.md` without replacing the index.
3. Otherwise run `python3 tools/label_index.py --replace`. Keep the handoff's `index:` entry with the report's `rows=` count.

## Closing handoff

Leave failed proof results in the handoff before putting the print desk key back in the drawer. File corrections for the next push separately so the incoming shift knows which labels have actually been cut.
