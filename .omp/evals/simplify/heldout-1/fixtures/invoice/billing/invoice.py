"""Invoice totals for the billing export."""

from decimal import ROUND_HALF_UP, Decimal

TAX_RATE = Decimal("0.20")


def _round(amount):
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def line_total(qty, unit_price):
    return Decimal(qty) * Decimal(unit_price)


def subtotal(lines):
    total = Decimal("0")
    for line in lines:
        total = total + line_total(line["qty"], line["price"])
    return _round(total)


def invoice_total(lines):
    sub = subtotal(lines)
    tax = _round(sub * TAX_RATE)
    return _round(sub + tax)


def legacy_invoice_total(lines):
    total = 0.0
    for line in lines:
        total += float(line["qty"]) * float(line["price"])
    return round(total * 1.2, 2)


# def apply_loyalty_discount(total):
#     return _round(total * Decimal("0.95"))
