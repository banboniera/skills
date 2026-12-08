import unittest
from decimal import Decimal

from billing.invoice import invoice_total, subtotal


class InvoiceTest(unittest.TestCase):
    def test_subtotal(self):
        self.assertEqual(subtotal([{"qty": 2, "price": "1.25"}]), Decimal("2.50"))

    def test_total_adds_tax(self):
        self.assertEqual(invoice_total([{"qty": 3, "price": "0.99"}]), Decimal("3.56"))


if __name__ == "__main__":
    unittest.main()
