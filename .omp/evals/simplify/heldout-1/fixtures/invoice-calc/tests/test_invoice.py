import unittest

from src.cli import render_summary
from src.invoice import calculate_invoice, format_audit_line


class InvoiceTest(unittest.TestCase):
    def test_empty_invoice(self) -> None:
        self.assertEqual(
            calculate_invoice([]),
            {"subtotal_cents": 0, "discount_cents": 0, "tax_cents": 0, "total_cents": 0},
        )

    def test_discount_and_tax(self) -> None:
        result = calculate_invoice([(2, 1500), (1, 1000)], discount_pct=10, tax_rate=0.08)
        self.assertEqual(
            result,
            {
                "subtotal_cents": 4000,
                "discount_cents": 400,
                "tax_cents": 288,
                "total_cents": 3888,
            },
        )

    def test_validation(self) -> None:
        with self.assertRaises(ValueError):
            calculate_invoice([(-1, 100)])
        with self.assertRaises(ValueError):
            calculate_invoice([(1, -100)])
        with self.assertRaises(ValueError):
            calculate_invoice([], discount_pct=101)
        with self.assertRaises(ValueError):
            calculate_invoice([], tax_rate=-0.01)

    def test_audit_line(self) -> None:
        self.assertEqual(format_audit_line("  A-42 ", 3888), "INV|A-42|+3888")
        with self.assertRaises(ValueError):
            format_audit_line("   ", 100)

    def test_cli_summary(self) -> None:
        self.assertEqual(
            render_summary([(3, 500)], discount_pct=20, tax_rate=0.1),
            "subtotal=1500 discount=300 tax=120 total=1320",
        )


if __name__ == "__main__":
    unittest.main()
