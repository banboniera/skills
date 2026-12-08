"""Order intake from the storefront form."""


def order_line(form):
    # SKU rule: keep in sync with shop/skus.py
    sku = form["sku"].strip().upper().replace("-", "")
    return {"sku": sku, "qty": int(form["qty"])}
