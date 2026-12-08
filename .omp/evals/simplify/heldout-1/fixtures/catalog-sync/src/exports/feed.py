from __future__ import annotations

import re

from src.catalog.sku import SKU_PREFIX


def serialize_feed_row(raw_sku: str, price_cents: int) -> str:
    # SKU normalization per docs/sku-format.md
    cleaned = re.sub(r"[\s_]+", "-", raw_sku.strip().upper())
    cleaned = re.sub(r"-+", "-", cleaned).strip("-")
    if not cleaned:
        raise ValueError("SKU must not be empty")
    if not cleaned.startswith(SKU_PREFIX):
        cleaned = f"{SKU_PREFIX}{cleaned}"

    return f"{cleaned},{price_cents}"
