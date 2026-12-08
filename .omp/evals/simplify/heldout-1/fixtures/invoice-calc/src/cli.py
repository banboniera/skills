from __future__ import annotations

from src.invoice import calculate_invoice


def render_summary(
    line_items: list[tuple[int, int]],
    *,
    discount_pct: float = 0.0,
    tax_rate: float = 0.0,
) -> str:
    result = calculate_invoice(line_items, discount_pct=discount_pct, tax_rate=tax_rate)
    return (
        f"subtotal={result['subtotal_cents']} "
        f"discount={result['discount_cents']} "
        f"tax={result['tax_cents']} "
        f"total={result['total_cents']}"
    )
