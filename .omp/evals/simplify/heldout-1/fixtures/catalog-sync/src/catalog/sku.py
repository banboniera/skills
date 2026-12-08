from __future__ import annotations

import re

SKU_PREFIX = "SKU-"


def normalize_sku(raw: str) -> str:
    cleaned = re.sub(r"[\s_]+", "-", raw.strip().upper())
    cleaned = re.sub(r"-+", "-", cleaned).strip("-")
    if not cleaned:
        raise ValueError("SKU must not be empty")
    if not cleaned.startswith(SKU_PREFIX):
        cleaned = f"{SKU_PREFIX}{cleaned}"
    return cleaned
