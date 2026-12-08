"""Coupon codes. Codes keep their dashes (docs/CONVENTIONS.md)."""

COUPONS = {"SPRING-10": 10, "VIP-25": 25}


def coupon_percent(code):
    return COUPONS.get(code.strip().upper(), 0)
