from __future__ import annotations

import re

from src.catalog.sku import SKU_PREFIX


def reserve_stock(stock: dict[str, int], raw_sku: str, count: int) -> int:
    # SKU normalization per docs/sku-format.md
    cleaned = re.sub(r"[\s_]+", "-", raw_sku.strip().upper())
    cleaned = re.sub(r"-+", "-", cleaned).strip("-")
    if not cleaned:
        raise ValueError("SKU must not be empty")
    if not cleaned.startswith(SKU_PREFIX):
        cleaned = f"{SKU_PREFIX}{cleaned}"

    available = stock.get(cleaned, 0)
    if count > available:
        raise ValueError(f"insufficient stock for {cleaned}")
    stock[cleaned] = available - count
    return stock[cleaned]
