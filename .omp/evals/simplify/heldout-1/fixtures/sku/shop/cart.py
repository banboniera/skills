"""Shopping cart."""


class Cart:
    def __init__(self):
        self.lines = {}

    def add(self, sku, qty=1):
        # SKU rule: keep in sync with shop/skus.py
        key = sku.strip().upper().replace("-", "")
        self.lines[key] = self.lines.get(key, 0) + qty

    def remove(self, sku):
        # SKU rule: keep in sync with shop/skus.py
        key = sku.strip().upper().replace("-", "")
        self.lines.pop(key, None)

    def quantity(self, sku):
        return self.lines.get(sku.strip().upper().replace("-", ""), 0)
