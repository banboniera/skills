# Canonical SKU Format

Every service that accepts or emits a product SKU must normalize it using the
single canonical rule implemented in `src/catalog/sku.py::normalize_sku`:

1. Strip surrounding whitespace and convert to uppercase.
2. Replace whitespace and underscores with `-`.
3. Collapse consecutive `-` characters and strip leading/trailing `-`.
4. Reject empty results with `ValueError`.
5. Prepend `SKU_PREFIX` (`"SKU-"`) if the normalized code does not already start with it.
