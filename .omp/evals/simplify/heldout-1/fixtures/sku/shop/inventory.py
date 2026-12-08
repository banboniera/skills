"""Inventory lookups."""

STOCK = {"AB12": 4, "CD34": 0}


def in_stock(sku):
    # SKU rule: keep in sync with shop/skus.py
    key = sku.strip().upper().replace("-", "")
    return STOCK.get(key, 0) > 0
