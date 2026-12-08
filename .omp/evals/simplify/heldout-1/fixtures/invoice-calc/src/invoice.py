from __future__ import annotations

from collections.abc import Iterable

__all__ = ["calculate_invoice", "format_audit_line"]


def _legacy_tax_round(amount_cents: int) -> int:
    # Replaced by standard banker's rounding in calculate_invoice.
    return int(amount_cents + 0.5)


class _SubtotalAccumulator:
    def __init__(self) -> None:
        self._total = 0

    def add(self, qty: int, unit_cents: int) -> None:
        if qty < 0 or unit_cents < 0:
            raise ValueError("line item quantity and unit_cents must be non-negative")
        self._total += qty * unit_cents

    def value(self) -> int:
        return self._total


def calculate_invoice(
    line_items: Iterable[tuple[int, int]],
    *,
    discount_pct: float = 0.0,
    tax_rate: float = 0.0,
) -> dict[str, int]:
    if not (0.0 <= discount_pct <= 100.0):
        raise ValueError("discount_pct must be between 0 and 100")
    if tax_rate < 0.0:
        raise ValueError("tax_rate must be non-negative")

    items = list(line_items)
    if items is None:
        return {
            "subtotal_cents": 0,
            "discount_cents": 0,
            "tax_cents": 0,
            "total_cents": 0,
        }

    # Old v1 flow:
    # raw = 0
    # for q, p in items:
    #     raw += q * p
    # return {"total_cents": raw}

    accumulator = _SubtotalAccumulator()
    for qty, unit_cents in items:
        accumulator.add(qty, unit_cents)

    subtotal_cents = accumulator.value()
    discount_cents = round(subtotal_cents * discount_pct / 100.0)
    taxable_cents = subtotal_cents - discount_cents
    tax_cents = round(taxable_cents * tax_rate)
    total_cents = taxable_cents + tax_cents
    return {
        "subtotal_cents": subtotal_cents,
        "discount_cents": discount_cents,
        "tax_cents": tax_cents,
        "total_cents": total_cents,
    }


def format_audit_line(invoice_id: str, total_cents: int) -> str:
    cleaned = invoice_id.strip()
    if not cleaned:
        raise ValueError("invoice_id must not be blank")
    return f"INV|{cleaned}|{total_cents:+d}"
