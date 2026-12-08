# orders

`python3 -m unittest` runs the tests.

## Public API

The supplier importer service imports these; keep them stable.

- `orders.parsing.load_rows(lines)`: `(sku, qty)` pairs from `sku,qty` lines,
  skipping lines without a quantity.
