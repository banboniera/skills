# Invoice Calculator

Calculates invoice totals from line items with optional percentage discounts and tax.

## Public API (`src.invoice`)

- `calculate_invoice(line_items, *, discount_pct=0, tax_rate=0)`: returns a dict with `subtotal_cents`, `discount_cents`, `tax_cents`, and `total_cents`.
- `format_audit_line(invoice_id, total_cents)`: formats a canonical ERP audit record (`INV|<id>|<signed_cents>`). Imported directly by downstream ERP export jobs; keep signature and output format stable even though no module inside this repo calls it.
