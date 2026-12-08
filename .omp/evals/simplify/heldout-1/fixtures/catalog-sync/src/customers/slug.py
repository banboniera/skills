from __future__ import annotations

import re

CUSTOMER_PREFIX = "CUST-"


def format_customer_slug(name: str) -> str:
    cleaned = re.sub(r"[\s_]+", "-", name.strip().upper())
    cleaned = re.sub(r"-+", "-", cleaned).strip("-")
    if not cleaned:
        raise ValueError("customer name must not be empty")
    if not cleaned.startswith(CUSTOMER_PREFIX):
        cleaned = f"{CUSTOMER_PREFIX}{cleaned}"
    return cleaned
