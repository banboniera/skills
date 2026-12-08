from __future__ import annotations

import re

from src.catalog.sku import SKU_PREFIX


def build_billable_item(raw_sku: str, unit_cents: int, qty: int) -> dict[str, object]:
    # SKU normalization per docs/sku-format.md
    cleaned = re.sub(r"[\s_]+", "-", raw_sku.strip().upper())
    cleaned = re.sub(r"-+", "-", cleaned).strip("-")
    if not cleaned:
        raise ValueError("SKU must not be empty")
    if not cleaned.startswith(SKU_PREFIX):
        cleaned = f"{SKU_PREFIX}{cleaned}"

    return {"sku": cleaned, "line_cents": unit_cents * qty}
