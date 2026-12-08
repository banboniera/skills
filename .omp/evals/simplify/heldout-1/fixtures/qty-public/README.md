# orders

`python3 -m unittest` runs the tests.

## Public API

The supplier importer service imports these; keep them stable.

- `orders.parsing.parse_qty(raw)`: the integer quantity in a CSV cell. A
  missing cell (`None`, as `csv.DictReader` gives for short rows) is `0`.
- `orders.parsing.load_rows(lines)`: `(sku, qty)` pairs from `sku,qty` lines,
  skipping lines without a quantity.
