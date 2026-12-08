from __future__ import annotations

import re

ZONE_PREFIX = "ZONE-"


def normalize_zone_code(code: str) -> str:
    cleaned = re.sub(r"[\s_]+", "-", code.strip().upper())
    cleaned = re.sub(r"-+", "-", cleaned).strip("-")
    if not cleaned:
        raise ValueError("zone code must not be empty")
    if not cleaned.startswith(ZONE_PREFIX):
        cleaned = f"{ZONE_PREFIX}{cleaned}"
    return cleaned
