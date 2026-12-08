"""Parse quantity columns from supplier CSV exports."""

__all__ = ["load_rows", "parse_qty"]


def parse_qty(raw):
    if raw is None:
        return 0
    return int(raw.strip())


def load_rows(lines):
    rows = []
    for line in lines:
        sku, _, qty = line.partition(",")
        if not qty.strip():
            continue
        rows.append((sku.strip(), parse_qty(qty)))
    return rows
