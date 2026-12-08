# Conventions

## SKUs

Every module that takes a SKU from outside (cart, orders, inventory, returns)
normalizes it with one rule: strip surrounding whitespace, uppercase, drop
dashes. `shop/skus.py` owns that rule. The modules must agree, or a SKU typed
as `ab-12 ` in the cart will not match `AB12` in inventory.

Coupon codes are not SKUs: they keep their dashes.
