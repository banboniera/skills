"""Return requests."""

from shop.skus import normalize_sku


def return_request(sku, reason):
    return {"sku": normalize_sku(sku), "reason": reason.strip()}
