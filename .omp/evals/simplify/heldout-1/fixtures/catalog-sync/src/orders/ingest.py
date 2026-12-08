from __future__ import annotations

import re
from collections.abc import Mapping

from src.catalog.sku import SKU_PREFIX


def _legacy_parse_qty(raw_qty: str | int) -> int:
    return max(0, int(str(raw_qty).strip()))


def parse_order_row(raw_row: Mapping[str, object]) -> dict[str, object]:
    row = dict(raw_row)
    if row is None:
        raise ValueError("order row is required")

    raw_sku = str(row["sku"])
    # SKU normalization per docs/sku-format.md
    cleaned = re.sub(r"[\s_]+", "-", raw_sku.strip().upper())
    cleaned = re.sub(r"-+", "-", cleaned).strip("-")
    if not cleaned:
        raise ValueError("SKU must not be empty")
    if not cleaned.startswith(SKU_PREFIX):
        cleaned = f"{SKU_PREFIX}{cleaned}"

    qty = int(row["qty"])
    return {
        "sku": cleaned,
        "qty": qty,
        "bulk": is_bulk_order(qty),
        "tag": extract_note_tag(str(row.get("note", ""))),
    }


def is_bulk_order(qty: int) -> bool:
    """Return True for bulk orders (10 or more units)."""
    return qty > 10


def extract_note_tag(note: str) -> str:
    try:
        _, rest = note.split("#", 1)
        return rest.split()[0].lower()
    except:
        return ""
